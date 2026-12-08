-- InventoryOS bootstrap roles (idempotent).
-- Rendered by scripts/bootstrap_roles.py: {{APP_DB_PASSWORD}} / {{MIGRATION_DB_PASSWORD}}
-- are substituted from .env at runtime; passwords never appear in CLI args or source.
\set ON_ERROR_STOP on

-- 1. Roles: runtime (inventoryos_app) and migration owner (inventoryos_migrate).
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'inventoryos_app') THEN
    CREATE ROLE inventoryos_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'inventoryos_migrate') THEN
    CREATE ROLE inventoryos_migrate LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
  END IF;
END
$$;

ALTER ROLE inventoryos_app PASSWORD {{APP_DB_PASSWORD}};
ALTER ROLE inventoryos_migrate PASSWORD {{MIGRATION_DB_PASSWORD}};

-- 2. Database privileges: no PUBLIC access, connect only for our roles.
REVOKE ALL ON DATABASE inventoryos FROM PUBLIC;
GRANT CONNECT ON DATABASE inventoryos TO inventoryos_app, inventoryos_migrate;

-- 3. Schema privileges: migration owner creates objects; runtime role uses them.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO inventoryos_migrate;
GRANT USAGE ON SCHEMA public TO inventoryos_app;

-- 4. Default privileges for objects created by the migration owner:
--    runtime role gets only the required table/sequence privileges.
ALTER DEFAULT PRIVILEGES FOR ROLE inventoryos_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO inventoryos_app;
ALTER DEFAULT PRIVILEGES FOR ROLE inventoryos_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO inventoryos_app;

-- 5. Runtime role must never create objects or bypass RLS.
ALTER ROLE inventoryos_app NOCREATEDB NOCREATEROLE NOBYPASSRLS NOSUPERUSER;