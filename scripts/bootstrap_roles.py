import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def read_env(path: pathlib.Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def main() -> int:
    env = read_env(ROOT / ".env")
    required = ["APP_DB_PASSWORD", "MIGRATION_DB_PASSWORD"]
    missing = [k for k in required if not env.get(k) or "replace-with" in env[k]]
    if missing:
        print(f"ERROR: missing or placeholder secrets in .env: {missing}", file=sys.stderr)
        return 1

    template = (ROOT / "backend" / "scripts" / "bootstrap_roles.sql").read_text()
    sql = template.replace("{{APP_DB_PASSWORD}}", quote_literal(env["APP_DB_PASSWORD"]))
    sql = sql.replace("{{MIGRATION_DB_PASSWORD}}", quote_literal(env["MIGRATION_DB_PASSWORD"]))

    result = subprocess.run(
        ["docker", "compose", "exec", "-T", "db",
         "psql", "-U", "inventoryos_admin", "-d", "inventoryos"],
        input=sql,
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        return result.returncode
    print(result.stdout.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())