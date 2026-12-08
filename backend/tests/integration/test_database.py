from sqlalchemy import text
from sqlalchemy.engine import Engine


def test_disposable_database_created(test_db_engine: Engine) -> None:
    with test_db_engine.connect() as connection:
        result = connection.execute(text("SELECT current_database(), current_user"))
        row = result.one()
        assert row[0] == "inventoryos_test"
        assert row[1] == "inventoryos_app"


def test_runtime_role_cannot_bypass_rls(test_db_engine: Engine) -> None:
    with test_db_engine.connect() as connection:
        result = connection.execute(
            text("SELECT rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user")
        )
        row = result.one()
        assert row[0] is False
        assert row[1] is False