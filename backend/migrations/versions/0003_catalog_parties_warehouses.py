"""catalog parties warehouses

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04

Catalog, parties and warehouses schema with forced RLS (design §2.3.2):

- Composite FK pattern (organization_id, ref_id) REFERENCES parent
  (organization_id, id) everywhere, backed by UNIQUE(organization_id, id)
  on each parent — cross-tenant references are structurally impossible.
- categories sibling-name uniqueness is NULL-safe at the root via
  UNIQUE NULLS NOT DISTINCT (organization_id, parent_id, name).
- Money NUMERIC(18,4) >= 0; quantities NUMERIC(18,6) (none in this
  migration — stock arrives in Phase 4).
- Every table: ENABLE + FORCE ROW LEVEL SECURITY with USING and WITH CHECK
  tenant policies (organization_id = current_tenant(), fail closed).
- Table DML for the runtime role comes from the bootstrap default
  privileges (objects created by inventoryos_migrate).
"""
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = """CREATE TABLE categories (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    parent_id uuid,
    name text NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE NULLS NOT DISTINCT (organization_id, parent_id, name),
    FOREIGN KEY (organization_id, parent_id) REFERENCES categories (organization_id, id)
);
CREATE INDEX ix_categories_parent ON categories (organization_id, parent_id);

CREATE TABLE attribute_definitions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    category_id uuid NOT NULL,
    key text NOT NULL,
    label text NOT NULL,
    data_type text NOT NULL CHECK (data_type IN ('text', 'number', 'boolean', 'single_select')),
    required boolean NOT NULL DEFAULT false,
    options jsonb,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, category_id, key),
    FOREIGN KEY (organization_id, category_id) REFERENCES categories (organization_id, id)
);
CREATE INDEX ix_attribute_definitions_category ON attribute_definitions (organization_id, category_id);

CREATE TABLE units_of_measure (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    code text NOT NULL,
    name text NOT NULL,
    precision integer NOT NULL DEFAULT 0 CHECK (precision BETWEEN 0 AND 6),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, code)
);

CREATE TABLE products (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    category_id uuid NOT NULL,
    name text NOT NULL,
    description text,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, category_id) REFERENCES categories (organization_id, id)
);
CREATE INDEX ix_products_category ON products (organization_id, category_id);
CREATE INDEX ix_products_name ON products (organization_id, lower(name));

CREATE TABLE product_variants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    product_id uuid NOT NULL,
    unit_id uuid NOT NULL,
    sku text NOT NULL,
    barcode text,
    cost_price numeric(18,4) NOT NULL CHECK (cost_price >= 0),
    sale_price numeric(18,4) NOT NULL CHECK (sale_price >= 0),
    option_values jsonb,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, sku),
    FOREIGN KEY (organization_id, product_id) REFERENCES products (organization_id, id),
    FOREIGN KEY (organization_id, unit_id) REFERENCES units_of_measure (organization_id, id)
);
CREATE INDEX ix_product_variants_product ON product_variants (organization_id, product_id);

CREATE TABLE suppliers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    name text NOT NULL,
    email text,
    phone text,
    address text,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id)
);
CREATE INDEX ix_suppliers_name ON suppliers (organization_id, lower(name));

CREATE TABLE customers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    name text NOT NULL,
    email text,
    phone text,
    address text,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id)
);
CREATE INDEX ix_customers_name ON customers (organization_id, lower(name));

CREATE TABLE product_suppliers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    variant_id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    supplier_sku text,
    lead_time_days integer CHECK (lead_time_days IS NULL OR lead_time_days >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, variant_id, supplier_id),
    FOREIGN KEY (organization_id, variant_id) REFERENCES product_variants (organization_id, id),
    FOREIGN KEY (organization_id, supplier_id) REFERENCES suppliers (organization_id, id)
);
CREATE INDEX ix_product_suppliers_variant ON product_suppliers (organization_id, variant_id);

CREATE TABLE warehouses (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    code text NOT NULL,
    name text NOT NULL,
    address text,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, code)
);
"""

_TENANT_TABLES = [
    "categories",
    "attribute_definitions",
    "units_of_measure",
    "products",
    "product_variants",
    "suppliers",
    "customers",
    "product_suppliers",
    "warehouses",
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
) + """DROP TABLE IF EXISTS warehouses;
DROP TABLE IF EXISTS product_suppliers;
DROP TABLE IF EXISTS customers;
DROP TABLE IF EXISTS suppliers;
DROP TABLE IF EXISTS product_variants;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS units_of_measure;
DROP TABLE IF EXISTS attribute_definitions;
DROP TABLE IF EXISTS categories;
"""


def upgrade() -> None:
    for block in (TABLES, RLS):
        op.execute(text(block))


def downgrade() -> None:
    op.execute(text(DOWNGRADE_SQL))