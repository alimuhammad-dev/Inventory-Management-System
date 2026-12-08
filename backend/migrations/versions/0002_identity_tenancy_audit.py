"""identity tenancy audit

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03

Identity, tenancy and audit schema with forced RLS and narrowly scoped
SECURITY DEFINER bootstrap functions. Design notes:

- Helpers current_tenant()/current_app_user() are STABLE and fail closed
  (NULL when the session setting is unset).
- Every tenant-owned table has ENABLE + FORCE ROW LEVEL SECURITY with
  USING and WITH CHECK policies. FORCE keeps even the table owner subject
  to policies; privileged access happens only inside SECURITY DEFINER
  functions owned by the migration role (pinned search_path), gated by
  `current_user = 'inventoryos_migrate'` policy disjuncts.
- audit_logs is append-only: UPDATE/DELETE revoked from the runtime role.
"""
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = """CREATE TABLE users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email varchar(320) NOT NULL UNIQUE CHECK (email = lower(email) AND position(' ' in email) = 0),
    password_hash text NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    is_platform_admin boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE refresh_sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES users (id),
    token_hash text NOT NULL UNIQUE,
    family_id uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_refresh_sessions_user ON refresh_sessions (user_id);

CREATE TABLE organizations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    slug text NOT NULL UNIQUE,
    industry text,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
    currency varchar(3) NOT NULL,
    timezone text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE organization_members (
    organization_id uuid NOT NULL REFERENCES organizations (id),
    user_id uuid NOT NULL REFERENCES users (id),
    role text NOT NULL CHECK (role IN
        ('owner', 'inventory_manager', 'warehouse_staff', 'purchasing_staff', 'sales_staff', 'viewer')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'removed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id, user_id)
);
CREATE INDEX ix_organization_members_user ON organization_members (user_id);

CREATE TABLE organization_settings (
    organization_id uuid PRIMARY KEY REFERENCES organizations (id),
    allow_negative_stock boolean NOT NULL DEFAULT false,
    preferences jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE invitations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations (id),
    email varchar(320) NOT NULL CHECK (email = lower(email)),
    role text NOT NULL CHECK (role IN
        ('owner', 'inventory_manager', 'warehouse_staff', 'purchasing_staff', 'sales_staff', 'viewer')),
    token_hash text NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_invitations_organization ON invitations (organization_id);

CREATE TABLE audit_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid REFERENCES organizations (id),
    actor_id uuid,
    action text NOT NULL,
    entity_type text NOT NULL,
    entity_id uuid,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_logs_organization_created ON audit_logs (organization_id, created_at);
"""

HELPERS = """CREATE FUNCTION current_tenant() RETURNS uuid
LANGUAGE sql STABLE
AS $$ SELECT NULLIF(current_setting('app.organization_id', true), '')::uuid $$;

CREATE FUNCTION current_app_user() RETURNS uuid
LANGUAGE sql STABLE
AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$;
"""

RLS = """ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;
CREATE POLICY users_select ON users FOR SELECT
    USING (id = current_app_user() OR current_user = 'inventoryos_migrate');
CREATE POLICY users_insert ON users FOR INSERT
    WITH CHECK (current_user = 'inventoryos_migrate');
CREATE POLICY users_update ON users FOR UPDATE
    USING (id = current_app_user() OR current_user = 'inventoryos_migrate')
    WITH CHECK (id = current_app_user() OR current_user = 'inventoryos_migrate');

ALTER TABLE refresh_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE refresh_sessions FORCE ROW LEVEL SECURITY;
CREATE POLICY refresh_sessions_all ON refresh_sessions
    USING (user_id = current_app_user() OR current_user = 'inventoryos_migrate')
    WITH CHECK (user_id = current_app_user() OR current_user = 'inventoryos_migrate');

ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE organizations FORCE ROW LEVEL SECURITY;
CREATE POLICY organizations_select ON organizations FOR SELECT
    USING (
        current_user = 'inventoryos_migrate'
        OR EXISTS (
            SELECT 1 FROM organization_members m
            WHERE m.organization_id = organizations.id
              AND m.user_id = current_app_user()
              AND m.status = 'active'
        )
    );
CREATE POLICY organizations_insert ON organizations FOR INSERT
    WITH CHECK (current_user = 'inventoryos_migrate');
CREATE POLICY organizations_update ON organizations FOR UPDATE
    USING (
        current_user = 'inventoryos_migrate'
        OR EXISTS (
            SELECT 1 FROM organization_members m
            WHERE m.organization_id = organizations.id
              AND m.user_id = current_app_user()
              AND m.status = 'active'
        )
    )
    WITH CHECK (
        current_user = 'inventoryos_migrate'
        OR EXISTS (
            SELECT 1 FROM organization_members m
            WHERE m.organization_id = organizations.id
              AND m.user_id = current_app_user()
              AND m.status = 'active'
        )
    );

ALTER TABLE organization_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE organization_members FORCE ROW LEVEL SECURITY;
CREATE POLICY organization_members_all ON organization_members
    USING (
        user_id = current_app_user()
        OR organization_id = current_tenant()
        OR current_user = 'inventoryos_migrate'
    )
    WITH CHECK (
        user_id = current_app_user()
        OR organization_id = current_tenant()
        OR current_user = 'inventoryos_migrate'
    );

ALTER TABLE organization_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE organization_settings FORCE ROW LEVEL SECURITY;
CREATE POLICY organization_settings_all ON organization_settings
    USING (organization_id = current_tenant() OR current_user = 'inventoryos_migrate')
    WITH CHECK (organization_id = current_tenant() OR current_user = 'inventoryos_migrate');

ALTER TABLE invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE invitations FORCE ROW LEVEL SECURITY;
CREATE POLICY invitations_all ON invitations
    USING (organization_id = current_tenant() OR current_user = 'inventoryos_migrate')
    WITH CHECK (organization_id = current_tenant() OR current_user = 'inventoryos_migrate');

ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_logs_select ON audit_logs FOR SELECT
    USING (organization_id = current_tenant() OR current_user = 'inventoryos_migrate');
CREATE POLICY audit_logs_insert ON audit_logs FOR INSERT
    WITH CHECK (organization_id = current_tenant() OR current_user = 'inventoryos_migrate');
"""

FUNCTIONS = """CREATE FUNCTION app_register_user(p_email text, p_password_hash text)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
    v_id uuid;
BEGIN
    INSERT INTO users (email, password_hash)
    VALUES (lower(p_email), p_password_hash)
    RETURNING id INTO v_id;
    RETURN v_id;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'email_taken'
            USING ERRCODE = '23505';
END;
$$;

CREATE FUNCTION app_auth_lookup_user(p_email text)
RETURNS TABLE (id uuid, password_hash text, status text, is_platform_admin boolean)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT u.id, u.password_hash, u.status, u.is_platform_admin
    FROM users u
    WHERE u.email = lower(p_email)
$$;

CREATE FUNCTION app_auth_load_refresh_session(p_token_hash text)
RETURNS TABLE (
    id uuid, user_id uuid, family_id uuid, expires_at timestamptz,
    used_at timestamptz, revoked_at timestamptz
)
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT s.id, s.user_id, s.family_id, s.expires_at, s.used_at, s.revoked_at
    FROM refresh_sessions s
    WHERE s.token_hash = p_token_hash
$$;

CREATE FUNCTION app_create_organization(
    p_name text, p_slug text, p_industry text,
    p_currency varchar(3), p_timezone text, p_owner_user_id uuid
)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
    v_org_id uuid;
BEGIN
    INSERT INTO organizations (name, slug, industry, currency, timezone)
    VALUES (p_name, p_slug, p_industry, p_currency, p_timezone)
    RETURNING id INTO v_org_id;

    INSERT INTO organization_settings (organization_id) VALUES (v_org_id);

    INSERT INTO organization_members (organization_id, user_id, role, status)
    VALUES (v_org_id, p_owner_user_id, 'owner', 'active');

    RETURN v_org_id;
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'slug_taken'
            USING ERRCODE = '23505';
END;
$$;

CREATE FUNCTION app_accept_invitation(p_token_hash text, p_user_id uuid)
RETURNS TABLE (organization_id uuid, role text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
    v_inv RECORD;
    v_existing RECORD;
BEGIN
    SELECT * INTO v_inv
    FROM invitations
    WHERE token_hash = p_token_hash
    FOR UPDATE;

    IF v_inv.id IS NULL THEN
        RAISE EXCEPTION 'invitation_invalid' USING ERRCODE = 'P0002';
    END IF;
    IF v_inv.used_at IS NOT NULL THEN
        RAISE EXCEPTION 'invitation_used' USING ERRCODE = 'P0002';
    END IF;
    IF v_inv.expires_at < now() THEN
        RAISE EXCEPTION 'invitation_expired' USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_existing
    FROM organization_members
    WHERE organization_members.organization_id = v_inv.organization_id
      AND organization_members.user_id = p_user_id
    FOR UPDATE;

    IF v_existing.organization_id IS NULL THEN
        INSERT INTO organization_members (organization_id, user_id, role, status)
        VALUES (v_inv.organization_id, p_user_id, v_inv.role, 'active');
    ELSIF v_existing.status = 'active' THEN
        RAISE EXCEPTION 'membership_exists' USING ERRCODE = 'P0003';
    ELSE
        UPDATE organization_members
        SET role = v_inv.role, status = 'active', updated_at = now()
        WHERE organization_members.organization_id = v_inv.organization_id
          AND organization_members.user_id = p_user_id;
    END IF;

    UPDATE invitations SET used_at = now() WHERE id = v_inv.id;

    RETURN QUERY SELECT v_inv.organization_id, v_inv.role;
END;
$$;

CREATE FUNCTION app_list_members(p_organization_id uuid)
RETURNS TABLE (user_id uuid, email text, role text, status text, created_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT m.user_id, u.email, m.role, m.status, m.created_at
    FROM organization_members m
    JOIN users u ON u.id = m.user_id
    WHERE m.organization_id = p_organization_id
      AND EXISTS (
          SELECT 1 FROM organization_members cm
          WHERE cm.organization_id = p_organization_id
            AND cm.user_id = current_app_user()
            AND cm.status = 'active'
      )
    ORDER BY m.created_at
$$;

CREATE FUNCTION app_member_status(p_organization_id uuid, p_email text)
RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT m.status
    FROM organization_members m
    JOIN users u ON u.id = m.user_id
    WHERE m.organization_id = p_organization_id
      AND u.email = p_email
    LIMIT 1
$$;
"""

GRANTS = """REVOKE UPDATE, DELETE ON audit_logs FROM inventoryos_app;
REVOKE EXECUTE ON FUNCTION current_tenant() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION current_app_user() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION current_tenant() TO inventoryos_app;
GRANT EXECUTE ON FUNCTION current_app_user() TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_register_user(text, text) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_auth_lookup_user(text) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_auth_load_refresh_session(text) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_create_organization(text, text, text, varchar(3), text, uuid) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_accept_invitation(text, uuid) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_list_members(uuid) TO inventoryos_app;
GRANT EXECUTE ON FUNCTION app_member_status(uuid, text) TO inventoryos_app;
REVOKE EXECUTE ON FUNCTION app_register_user(text, text) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_auth_lookup_user(text) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_auth_load_refresh_session(text) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_create_organization(text, text, text, varchar(3), text, uuid) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_accept_invitation(text, uuid) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_list_members(uuid) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app_member_status(uuid, text) FROM PUBLIC;
"""

DOWNGRADE_SQL = """DROP POLICY IF EXISTS users_select ON users;
DROP POLICY IF EXISTS users_insert ON users;
DROP POLICY IF EXISTS users_update ON users;
DROP POLICY IF EXISTS refresh_sessions_all ON refresh_sessions;
DROP POLICY IF EXISTS organizations_select ON organizations;
DROP POLICY IF EXISTS organizations_insert ON organizations;
DROP POLICY IF EXISTS organizations_update ON organizations;
DROP POLICY IF EXISTS organization_members_all ON organization_members;
DROP POLICY IF EXISTS organization_settings_all ON organization_settings;
DROP POLICY IF EXISTS invitations_all ON invitations;
DROP POLICY IF EXISTS audit_logs_select ON audit_logs;
DROP POLICY IF EXISTS audit_logs_insert ON audit_logs;
DROP FUNCTION IF EXISTS app_member_status(uuid, text);
DROP FUNCTION IF EXISTS app_list_members(uuid);
DROP FUNCTION IF EXISTS app_accept_invitation(text, uuid);
DROP FUNCTION IF EXISTS app_create_organization(text, text, text, varchar(3), text, uuid);
DROP FUNCTION IF EXISTS app_auth_load_refresh_session(text);
DROP FUNCTION IF EXISTS app_auth_lookup_user(text);
DROP FUNCTION IF EXISTS app_register_user(text, text);
DROP TABLE IF EXISTS audit_logs;
DROP TABLE IF EXISTS invitations;
DROP TABLE IF EXISTS organization_settings;
DROP TABLE IF EXISTS organization_members;
DROP TABLE IF EXISTS organizations;
DROP TABLE IF EXISTS refresh_sessions;
DROP TABLE IF EXISTS users;
DROP FUNCTION IF EXISTS current_app_user();
DROP FUNCTION IF EXISTS current_tenant();
"""


def upgrade() -> None:
    for block in (TABLES, HELPERS, RLS, FUNCTIONS, GRANTS):
        op.execute(text(block))


def downgrade() -> None:
    op.execute(text(DOWNGRADE_SQL))