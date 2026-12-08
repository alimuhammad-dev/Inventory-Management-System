import secrets
import pathlib

p = pathlib.Path(".env")
existing = {}
if p.exists():
    for line in p.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            existing[k.strip()] = v.strip()


def gen():
    return secrets.token_urlsafe(36)


vals = {
    "POSTGRES_PORT": "5434",
    "POSTGRES_PASSWORD": gen(),
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "5434",
    "DB_NAME": "inventoryos",
    "DB_ADMIN_USER": "inventoryos_admin",
    "APP_DB_USER": "inventoryos_app",
    "APP_DB_PASSWORD": gen(),
    "MIGRATION_DB_USER": "inventoryos_migrate",
    "MIGRATION_DB_PASSWORD": gen(),
    "SECRET_KEY": secrets.token_urlsafe(48),
    "ENV": "development",
    "CORS_ORIGINS": "http://localhost:5173,http://127.0.0.1:5173",
}
vals["DB_ADMIN_PASSWORD"] = vals["POSTGRES_PASSWORD"]
for k, v in list(vals.items()):
    if k in existing and existing[k] and "replace-with" not in existing[k]:
        vals[k] = existing[k]
p.write_text("\n".join(f"{k}={v}" for k, v in vals.items()) + "\n")
print(f"env-written {len(vals)} keys")