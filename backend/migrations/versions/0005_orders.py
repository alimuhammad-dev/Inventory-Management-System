"""orders

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04

Purchasing and sales schema with forced RLS (design §2.3.2, tasks 5.1/5.3):

- purchase_orders: supplier composite FK, status check per the §2.1.3.3
  state machine, currency snapshot (the organization's currency at creation).
- purchase_order_items: UNIQUE (organization_id, order_id, variant_id),
  ordered_quantity > 0, unit_cost >= 0 snapshot (NUMERIC(18,4) like catalog
  prices), received_quantity BETWEEN 0 AND ordered_quantity CHECK backstop.
- goods_receipts (+items): warehouse composite FK, idempotency key, item
  quantity > 0, composite FK to the received order item.
- sales_orders / sales_order_items / fulfillments (+items): the exact mirror
  with customer, unit_price snapshot, fulfilled_quantity backstop.
- Composite FK pattern (organization_id, ref_id) everywhere; suppliers and
  customers already carry UNIQUE (organization_id, id) from 0003.
- Every table: ENABLE + FORCE ROW LEVEL SECURITY with fail-closed tenant
  policies. DML for the runtime role comes from the bootstrap default
  privileges (objects created by inventoryos_migrate).
"""
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PO_STATUSES = "('draft','submitted','partially_received','received','closed','cancelled')"
SO_STATUSES = "('draft','confirmed','partially_fulfilled','fulfilled','closed','cancelled')"

TABLES = f"""CREATE TABLE purchase_orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    supplier_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'draft' CHECK (status IN {PO_STATUSES}),
    currency text NOT NULL,
    reference text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, supplier_id) REFERENCES suppliers (organization_id, id)
);
CREATE INDEX ix_purchase_orders_org_status ON purchase_orders (organization_id, status, created_at);

CREATE TABLE purchase_order_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    order_id uuid NOT NULL,
    variant_id uuid NOT NULL,
    ordered_quantity numeric(18,6) NOT NULL CHECK (ordered_quantity > 0),
    unit_cost numeric(18,4) NOT NULL CHECK (unit_cost >= 0),
    received_quantity numeric(18,6) NOT NULL DEFAULT 0
        CHECK (received_quantity >= 0 AND received_quantity <= ordered_quantity),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, order_id, variant_id),
    FOREIGN KEY (organization_id, order_id) REFERENCES purchase_orders (organization_id, id),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id)
);

CREATE TABLE goods_receipts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    order_id uuid NOT NULL,
    warehouse_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'completed' CHECK (status IN ('completed')),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, order_id) REFERENCES purchase_orders (organization_id, id),
    FOREIGN KEY (organization_id, warehouse_id) REFERENCES warehouses (organization_id, id)
);
CREATE INDEX ix_goods_receipts_order ON goods_receipts (organization_id, order_id, created_at);

CREATE TABLE goods_receipt_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    receipt_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    quantity numeric(18,6) NOT NULL CHECK (quantity > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, receipt_id) REFERENCES goods_receipts (organization_id, id),
    FOREIGN KEY (organization_id, order_item_id) REFERENCES purchase_order_items (organization_id, id)
);

CREATE TABLE sales_orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    customer_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'draft' CHECK (status IN {SO_STATUSES}),
    currency text NOT NULL,
    reference text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, customer_id) REFERENCES customers (organization_id, id)
);
CREATE INDEX ix_sales_orders_org_status ON sales_orders (organization_id, status, created_at);

CREATE TABLE sales_order_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    order_id uuid NOT NULL,
    variant_id uuid NOT NULL,
    ordered_quantity numeric(18,6) NOT NULL CHECK (ordered_quantity > 0),
    unit_price numeric(18,4) NOT NULL CHECK (unit_price >= 0),
    fulfilled_quantity numeric(18,6) NOT NULL DEFAULT 0
        CHECK (fulfilled_quantity >= 0 AND fulfilled_quantity <= ordered_quantity),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, order_id, variant_id),
    FOREIGN KEY (organization_id, order_id) REFERENCES sales_orders (organization_id, id),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id)
);

CREATE TABLE fulfillments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    order_id uuid NOT NULL,
    warehouse_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'completed' CHECK (status IN ('completed')),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, order_id) REFERENCES sales_orders (organization_id, id),
    FOREIGN KEY (organization_id, warehouse_id) REFERENCES warehouses (organization_id, id)
);
CREATE INDEX ix_fulfillments_order ON fulfillments (organization_id, order_id, created_at);

CREATE TABLE fulfillment_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    fulfillment_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    quantity numeric(18,6) NOT NULL CHECK (quantity > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, fulfillment_id) REFERENCES fulfillments (organization_id, id),
    FOREIGN KEY (organization_id, order_item_id) REFERENCES sales_order_items (organization_id, id)
);
"""

_TENANT_TABLES = [
    "purchase_orders",
    "purchase_order_items",
    "goods_receipts",
    "goods_receipt_items",
    "sales_orders",
    "sales_order_items",
    "fulfillments",
    "fulfillment_items",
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

DOWNGRADE_SQL = "".join(
    f"DROP POLICY IF EXISTS {table}_all ON {table};\n" for table in reversed(_TENANT_TABLES)
) + """DROP TABLE IF EXISTS fulfillment_items;
DROP TABLE IF EXISTS fulfillments;
DROP TABLE IF EXISTS sales_order_items;
DROP TABLE IF EXISTS sales_orders;
DROP TABLE IF EXISTS goods_receipt_items;
DROP TABLE IF EXISTS goods_receipts;
DROP TABLE IF EXISTS purchase_order_items;
DROP TABLE IF EXISTS purchase_orders;
"""


def upgrade() -> None:
    for block in (TABLES, RLS):
        op.execute(text(block))


def downgrade() -> None:
    op.execute(text(DOWNGRADE_SQL))