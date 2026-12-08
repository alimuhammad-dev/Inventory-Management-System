import pathlib
import os
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent

env: dict[str, str] = {}
for line in (ROOT / ".env").read_text().splitlines():
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()

full_env = dict(os.environ)

queries = [
    "SELECT current_user, rolsuper, rolbypassrls, rolcreatedb FROM pg_roles WHERE rolname = 'inventoryos_app';",
    "SELECT count(*) AS owned_tables FROM pg_tables WHERE tableowner = 'inventoryos_app';",
    "SELECT has_schema_privilege('inventoryos_app', 'public', 'USAGE') AS schema_usage, has_schema_privilege('inventoryos_app', 'public', 'CREATE') AS schema_create;",
]

for user, key in [("inventoryos_app", "APP_DB_PASSWORD"), ("inventoryos_migrate", "MIGRATION_DB_PASSWORD")]:
    result = subprocess.run(
        ["docker", "compose", "exec", "-T", "db", "psql", "-U", user, "-d", "inventoryos", "-c", queries[0]],
        capture_output=True, text=True, cwd=ROOT,
        env={**full_env, "PGPASSWORD": env[key]},
    )
    print(f"--- connect as {user} (rc={result.returncode}) ---")
    print(result.stdout.strip() or result.stderr.strip())

result = subprocess.run(
    ["docker", "compose", "exec", "-T", "db", "psql", "-U", "inventoryos_admin", "-d", "inventoryos",
     "-c", queries[1], "-c", queries[2]],
    capture_output=True, text=True, cwd=ROOT,
)
print("--- ownership / schema privileges ---")
print(result.stdout.strip())