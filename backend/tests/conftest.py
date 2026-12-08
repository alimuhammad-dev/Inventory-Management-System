import os
import pathlib

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent

# All database-backed tests run against the disposable inventoryos_test database
# on the real PostgreSQL instance (never SQLite, never the dev database).
# Forced unconditionally: the Compose backend service exports DB_NAME=inventoryos
# for the dev app, and setdefault would let that leak in — making the test session
# treat the DEV database as its "disposable" one (drop/recreate/drop).
os.environ["DB_NAME"] = "inventoryos_test"

ENV: dict[str, str] = {}
for line in (ROOT / ".env").read_text().splitlines():
    if line and not line.strip().startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip()

OVERRIDABLE = [
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_ADMIN_USER",
    "DB_ADMIN_PASSWORD",
    "APP_DB_USER",
    "APP_DB_PASSWORD",
    "MIGRATION_DB_USER",
    "MIGRATION_DB_PASSWORD",
]
for key in OVERRIDABLE:
    if os.environ.get(key):
        ENV[key] = os.environ[key]

TEST_DB_NAME = os.environ["DB_NAME"]


def admin_url(database: str) -> str:
    return (
        f"postgresql+psycopg://{ENV['DB_ADMIN_USER']}:{ENV['DB_ADMIN_PASSWORD']}"
        f"@{ENV['DB_HOST']}:{ENV['DB_PORT']}/{database}"
    )


def app_url(database: str) -> str:
    return (
        f"postgresql+psycopg://{ENV['APP_DB_USER']}:{ENV['APP_DB_PASSWORD']}"
        f"@{ENV['DB_HOST']}:{ENV['DB_PORT']}/{database}"
    )


def run_migrations(database: str) -> None:
    """Apply Alembic migrations with migration credentials against the test database."""
    from alembic import command
    from alembic.config import Config

    os.environ["DB_NAME"] = database
    backend = ROOT / "backend"
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "migrations"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def test_db_engine() -> Engine:
    """Create a disposable test database on the real PostgreSQL instance, migrate to head."""
    server = create_engine(admin_url("postgres"), isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
    server.dispose()

    setup = create_engine(admin_url(TEST_DB_NAME))
    with setup.connect() as connection:
        connection.execute(
            text(f"GRANT CONNECT ON DATABASE {TEST_DB_NAME} TO inventoryos_app, inventoryos_migrate")
        )
        connection.execute(text("GRANT USAGE, CREATE ON SCHEMA public TO inventoryos_migrate"))
        connection.execute(text("GRANT USAGE ON SCHEMA public TO inventoryos_app"))
        connection.execute(
            text(
                "ALTER DEFAULT PRIVILEGES FOR ROLE inventoryos_migrate IN SCHEMA public "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO inventoryos_app"
            )
        )
        connection.execute(
            text(
                "ALTER DEFAULT PRIVILEGES FOR ROLE inventoryos_migrate IN SCHEMA public "
                "GRANT USAGE, SELECT ON SEQUENCES TO inventoryos_app"
            )
        )
        connection.commit()
    setup.dispose()

    run_migrations(TEST_DB_NAME)

    engine = create_engine(app_url(TEST_DB_NAME))
    yield engine
    engine.dispose()

    server = create_engine(admin_url("postgres"), isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
    server.dispose()


@pytest.fixture()
def test_db_connection(test_db_engine: Engine):
    with test_db_engine.connect() as connection:
        yield connection
        connection.rollback()


@pytest.fixture()
def api_client(test_db_engine: Engine):
    from fastapi.testclient import TestClient

    from inventory_os.database import reset_engine
    from inventory_os.main import app
    from inventory_os.modules.auth import service
    from inventory_os.modules.organizations import service as organizations_service

    reset_engine()
    service.login_limiter.reset()
    service.register_limiter.reset()
    organizations_service.invite_limiter.reset()
    with TestClient(app) as client:
        yield client
    reset_engine()