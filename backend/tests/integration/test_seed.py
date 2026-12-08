"""Task 3.6 — dev-only seed command: idempotency and tenant-scoped uniqueness.

Loads scripts/seed_dev.py by path (scripts/ is not a package), runs it twice
against the disposable test database and asserts that the second run creates
nothing while both organizations coexist with the same SKU and warehouse code.
"""

import importlib.util
import pathlib

from sqlalchemy import text
from sqlmodel import Session

_SCRIPT = pathlib.Path(__file__).resolve().parent.parent.parent / "scripts" / "seed_dev.py"


def _load_seed_module():
    spec = importlib.util.spec_from_file_location("seed_dev", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seed_is_idempotent_and_tenant_scoped(test_db_engine):
    seed_dev = _load_seed_module()

    with Session(test_db_engine) as session:
        first = seed_dev.seed(session)
        second = seed_dev.seed(session)

    # First run creates the full fixture set; second run creates nothing.
    assert first["created"] == {
        "users": 2,
        "organizations": 2,
        "units": 2,
        "warehouses": 2,
        "categories": 4,
        "attribute_definitions": 5,
        "products": 4,
        "variants": 4,
    }
    assert all(count == 0 for count in second["created"].values())
    # Organization identities are stable across runs.
    assert first["organization_ids"] == second["organization_ids"]
    assert len(set(first["organization_ids"])) == 2

    # Both organizations coexist with the same SKU and warehouse code —
    # uniqueness is tenant-scoped, not global.
    with Session(test_db_engine) as session:
        for org_id in first["organization_ids"]:
            session.execute(
                text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_id}
            )
            skus = session.execute(
                text("SELECT sku FROM product_variants WHERE sku = 'SKU-001'")
            ).scalars().all()
            warehouse_codes = session.execute(
                text("SELECT code FROM warehouses WHERE code = 'MAIN'")
            ).scalars().all()
            assert skus == ["SKU-001"]
            assert warehouse_codes == ["MAIN"]