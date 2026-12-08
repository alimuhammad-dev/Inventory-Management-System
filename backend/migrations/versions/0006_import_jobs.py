"""import jobs

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07

CSV product import job tracking (design §2.2.2.10, lifecycle §2.1.3.4,
tasks 6.3):

- import_jobs: one row per preview upload with the lifecycle status
  validating|rejected|validated|committed|failed, per-row validation
  results and normalized row data (JSONB), result counts and the actor.
- rows_data stores the preview-valid normalized rows so commit takes only
  the job id; validation_results stores the per-row preview outcomes.
- actor_id references the global users table (identity is not
  tenant-scoped); organization_id carries the tenant FK.
- ENABLE + FORCE ROW LEVEL SECURITY with the fail-closed tenant policy;
  DML for the runtime role comes from the bootstrap default privileges
  (objects created by inventoryos_migrate).
"""
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_STATUSES = "('validating','rejected','validated','committed','failed')"

TABLES = f"""CREATE TABLE import_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    actor_id uuid NOT NULL REFERENCES users (id),
    filename text NOT NULL,
    status text NOT NULL DEFAULT 'validating' CHECK (status IN {JOB_STATUSES}),
    total_rows integer NOT NULL DEFAULT 0 CHECK (total_rows >= 0),
    counts jsonb NOT NULL DEFAULT '{{}}'::jsonb,
    validation_results jsonb NOT NULL DEFAULT '[]'::jsonb,
    rows_data jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    committed_at timestamptz,
    UNIQUE (organization_id, id)
);
CREATE INDEX ix_import_jobs_org_created ON import_jobs (organization_id, created_at, id);
"""

_TENANT_TABLES = [
    "import_jobs",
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
) + """DROP TABLE IF EXISTS import_jobs;
"""


def upgrade() -> None:
    for block in (TABLES, RLS):
        op.execute(text(block))


def downgrade() -> None:
    op.execute(text(DOWNGRADE_SQL))