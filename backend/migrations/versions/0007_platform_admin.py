"""platform admin

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-07

Platform administration (design §2.2.2.12, G12, tasks 6.5):

- SECURITY DEFINER admin functions owned by the migration role with a
  pinned search_path. organizations RLS hides non-member rows from the
  runtime role, so platform-wide list/count/status access must run
  definer-owned; the `current_user = 'inventoryos_migrate'` policy
  disjuncts admit it (FORCE ROW LEVEL SECURITY keeps the owner subject
  to policies otherwise).
- Every function re-checks the caller's is_platform_admin flag from the
  session user (fail closed: no flag or no session user -> no rows /
  insufficient_privilege). The API dependency is defense in front, not
  the gate; migration credentials are never used by the API.
- app_admin_set_organization_status writes the audit row itself: on
  admin paths the runtime role has no tenant context, so audit_logs RLS
  would reject a service-level append. The platform marker (design
  §2.2.2.11) travels in the metadata.
- EXECUTE granted only to inventoryos_app and revoked from PUBLIC.
"""
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS = """CREATE FUNCTION app_admin_list_organizations(p_status text, p_limit integer, p_offset integer)
RETURNS TABLE (id uuid, name text, slug text, status text, member_count bigint, created_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT o.id, o.name, o.slug, o.status,
           (SELECT count(*) FROM organization_members m
             WHERE m.organization_id = o.id AND m.status = 'active') AS member_count,
           o.created_at
    FROM organizations o
    WHERE (p_status IS NULL OR p_status = '' OR o.status = p_status)
      AND EXISTS (
          SELECT 1 FROM users u
          WHERE u.id = current_app_user() AND u.is_platform_admin
      )
    ORDER BY o.created_at, o.id
    LIMIT p_limit OFFSET p_offset
$$;

CREATE FUNCTION app_admin_count_organizations(p_status text)
RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT count(*) FROM organizations o
    WHERE (p_status IS NULL OR p_status = '' OR o.status = p_status)
      AND EXISTS (
          SELECT 1 FROM users u
          WHERE u.id = current_app_user() AND u.is_platform_admin
      )
$$;

CREATE FUNCTION app_admin_set_organization_status(p_organization_id uuid, p_target_status text)
RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
    v_previous text;
BEGIN
    IF p_target_status NOT IN ('active', 'suspended') THEN
        RAISE EXCEPTION 'invalid_target_status' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM users WHERE id = current_app_user() AND is_platform_admin
    ) THEN
        RAISE EXCEPTION 'not_platform_admin' USING ERRCODE = '42501';
    END IF;

    SELECT status INTO v_previous FROM organizations
    WHERE id = p_organization_id
    FOR UPDATE;

    IF v_previous IS NULL THEN
        RAISE EXCEPTION 'organization_not_found' USING ERRCODE = 'P0002';
    END IF;
    IF v_previous = p_target_status THEN
        RAISE EXCEPTION 'invalid_state' USING ERRCODE = 'P0003';
    END IF;

    UPDATE organizations
    SET status = p_target_status, updated_at = now()
    WHERE id = p_organization_id;

    INSERT INTO audit_logs (organization_id, actor_id, action, entity_type, entity_id, metadata)
    VALUES (p_organization_id, current_app_user(), 'org.status_changed', 'organization',
            p_organization_id,
            jsonb_build_object('platform', true, 'from', v_previous, 'to', p_target_status));

    RETURN p_target_status;
END;
$$;
"""

GRANTS = """GRANT EXECUTE ON FUNCTION app_admin_list_organizations(text, integer, integer) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_admin_count_organizations(text) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_admin_set_organization_status(uuid, text) TO inventoryos_app;
REVOKE EXECUTE ON FUNCTION app_admin_list_organizations(text, integer, integer) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_admin_count_organizations(text) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_admin_set_organization_status(uuid, text) FROM PUBLIC;
"""

DOWNGRADE_SQL = """DROP FUNCTION IF EXISTS app_admin_set_organization_status(uuid, text);
DROP FUNCTION IF EXISTS app_admin_count_organizations(text);
DROP FUNCTION IF EXISTS app_admin_list_organizations(text, integer, integer);
"""


def upgrade() -> None:
    for block in (FUNCTIONS, GRANTS):
        op.execute(text(block))


def downgrade() -> None:
    op.execute(text(DOWNGRADE_SQL))