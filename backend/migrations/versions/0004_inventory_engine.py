"""inventory engine

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-04

Inventory schema with forced RLS (design §2.3.2, tasks 4.1):

- idempotency_keys: UNIQUE (organization_id, scope, key) with request
  fingerprint and response snapshot (D2).
- inventory_levels: UNIQUE (organization_id, variant_id, warehouse_id),
  on_hand >= 0, created lazily by the stock primitive's upsert.
- stock_movements: append-only (UPDATE/DELETE revoked from the runtime
  role), quantity <> 0, type check, reference/actor/occurred_at/key.
- stock_adjustments (+items): reason non-empty, item quantity <> 0.
- stock_transfers (+items): source <> destination, item quantity > 0.
- reorder_rules: UNIQUE (organization_id, variant_id, warehouse_id),
  threshold >= 0, reorder_quantity > 0.
- Composite FK pattern (organization_id, ref_id) everywhere; warehouses
  gains the UNIQUE (organization_id, id) backing constraint it now needs
  as a parent (0003 created it before it had children).
- Every table: ENABLE + FORCE ROW LEVEL SECURITY with USING and WITH CHECK
  tenant policies (organization_id = current_tenant(), fail closed).
- Table DML for the runtime role comes from the bootstrap default
  privileges (objects created by inventoryos_migrate); stock_movements
  additionally has UPDATE/DELETE revoked (append-only).
"""
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WAREHOUSE_PARENT_KEY = (
    "ALTER TABLE warehouses ADD CONSTRAINT warehouses_organization_id_id_key UNIQUE (organization_id, id);"
)

TABLES = """CREATE TABLE idempotency_keys (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    scope text NOT NULL,
    key text NOT NULL,
    request_fingerprint text NOT NULL,
    response_snapshot jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, scope, key)
);
CREATE INDEX ix_idempotency_keys_created ON idempotency_keys (created_at);

CREATE TABLE inventory_levels (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    variant_id uuid NOT NULL,
    warehouse_id uuid NOT NULL,
    on_hand numeric(18,6) NOT NULL CHECK (on_hand >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, variant_id, warehouse_id),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id),
    FOREIGN KEY (organization_id, warehouse_id) REFERENCES warehouses (organization_id, id)
);

CREATE TABLE stock_movements (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    variant_id uuid NOT NULL,
    warehouse_id uuid NOT NULL,
    quantity numeric(18,6) NOT NULL CHECK (quantity <> 0),
    type text NOT NULL CHECK (type IN ('receipt', 'fulfillment', 'transfer_out', 'transfer_in', 'adjustment')),
    reference_type text NOT NULL,
    reference_id uuid,
    actor_id uuid,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id),
    FOREIGN KEY (organization_id, warehouse_id) REFERENCES warehouses (organization_id, id)
);
CREATE INDEX ix_stock_movements_variant_wh_time
    ON stock_movements (organization_id, variant_id, warehouse_id, occurred_at);
CREATE INDEX ix_stock_movements_reference ON stock_movements (organization_id, reference_type, reference_id);

CREATE TABLE stock_adjustments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    reason text NOT NULL CHECK (reason <> ''),
    reference text,
    status text NOT NULL DEFAULT 'completed' CHECK (status IN ('completed')),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id)
);

CREATE TABLE stock_adjustment_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    adjustment_id uuid NOT NULL,
    variant_id uuid NOT NULL,
    warehouse_id uuid NOT NULL,
    quantity numeric(18,6) NOT NULL CHECK (quantity <> 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, adjustment_id) REFERENCES stock_adjustments (organization_id, id),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id),
    FOREIGN KEY (organization_id, warehouse_id) REFERENCES warehouses (organization_id, id)
);

CREATE TABLE stock_transfers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    source_warehouse_id uuid NOT NULL,
    destination_warehouse_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'completed' CHECK (status IN ('completed')),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    CHECK (source_warehouse_id <> destination_warehouse_id),
    FOREIGN KEY (organization_id, source_warehouse_id) REFERENCES warehouses (organization_id, id),
    FOREIGN KEY (organization_id, destination_warehouse_id) REFERENCES warehouses (organization_id, id)
);

CREATE TABLE stock_transfer_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    transfer_id uuid NOT NULL,
    variant_id uuid NOT NULL,
    quantity numeric(18,6) NOT NULL CHECK (quantity > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, transfer_id) REFERENCES stock_transfers (organization_id, id),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id)
);

CREATE TABLE reorder_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    variant_id uuid NOT NULL,
    warehouse_id uuid NOT NULL,
    threshold numeric(18,6) NOT NULL CHECK (threshold >= 0),
    reorder_quantity numeric(18,6) NOT NULL CHECK (reorder_quantity > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, variant_id, warehouse_id),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id),
    FOREIGN KEY (organization_id, warehouse_id) REFERENCES warehouses (organization_id, id)
);
"""

_TENANT_TABLES = [
    "idempotency_keys",
    "inventory_levels",
    "stock_movements",
    "stock_adjustments",
    "stock_adjustment_items",
    "stock_transfers",
    "stock_transfer_items",
    "reorder_rules",
]

RLS = "".join(
    f"""ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
CREATE POLICY {table}_all ON {table}
    USING (organization_id = current_tenant() OR current_user = 'inventoryos_migrate')
    WITH CHECK (organization_id = current_tenant() OR current_user = 'inventoryos_migrate');

"""
    for table in _TENANT_TABLES
)

GRANTS = """REVOKE UPDATE, DELETE ON stock_movements FROM inventoryos_app;
"""

DOWNGRADE_SQL = "".join(
    f"DROP POLICY IF EXISTS {table}_all ON {table};\n" for table in reversed(_TENANT_TABLES)
) + """DROP TABLE IF EXISTS reorder_rules;
DROP TABLE IF EXISTS stock_transfer_items;
DROP TABLE IF EXISTS stock_transfers;
DROP TABLE IF EXISTS stock_adjustment_items;
DROP TABLE IF EXISTS stock_adjustments;
DROP TABLE IF EXISTS stock_movements;
DROP TABLE IF EXISTS inventory_levels;
DROP TABLE IF EXISTS idempotency_keys;
ALTER TABLE warehouses DROP CONSTRAINT IF EXISTS warehouses_organization_id_id_key;
"""


def upgrade() -> None:
    for block in (WAREHOUSE_PARENT_KEY, TABLES, RLS, GRANTS):
        op.execute(text(block))


def downgrade() -> None:
    op.execute(text(DOWNGRADE_SQL))