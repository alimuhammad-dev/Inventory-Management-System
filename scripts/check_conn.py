import pathlib

import psycopg

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENV: dict[str, str] = {}
for line in (ROOT / ".env").read_text().splitlines():
    if line and not line.strip().startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip()

targets = [
    ("127.0.0.1", 5434),
    ("localhost", 5434),
    ("::1", 5434),
]
for host, port in targets:
    try:
        with psycopg.connect(
            host=host, port=port, dbname="postgres",
            user=ENV["DB_ADMIN_USER"], password=ENV["DB_ADMIN_PASSWORD"], connect_timeout=5,
        ) as conn:
            print(f"{host}:{port} -> connected ok")
    except Exception as exc:
        print(f"{host}:{port} -> FAILED: {type(exc).__name__}")