"""Reconciliation command tests (tasks 4.5 verify).

- reconciliation passes after normal stock operations
- a deliberately diverged balance in the disposable test database is detected
  (test-only manipulation via direct balance update), then repaired
"""
import importlib.util
import pathlib

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
ADJUSTMENTS = "/api/v1/inventory/adjustments"
TRANSFERS = "/api/v1/inventory/transfers"

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "reconcile.py"


def reconcile_main() -> int:
    spec = importlib.util.spec_from_file_location("reconcile", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.main()


def seed_stock(api_client: TestClient, suffix: str) -> str:
    """Owner + org + variant + two warehouses, then real stock operations."""
    owner = api_client.post(
        f"{AUTH}/register",
        json={"email": f"inv-rec-{suffix}@example.com", "password": "GoodPass1234"},
    )
    assert owner.status_code == 201, owner.text
    headers = {"Authorization": f"Bearer {owner.json()['access_token']}"}
    org = api_client.post(
        ORG, json={"name": f"Rec Org {suffix}", "currency": "USD", "timezone": "UTC"},
        headers=headers,
    )
    assert org.status_code == 201, org.text
    th = {**headers, "X-Organization-Id": org.json()["id"]}

    category = api_client.post("/api/v1/categories", json={"name": "Root"}, headers=th)
    assert category.status_code == 201, category.text
    unit = api_client.post(
        "/api/v1/units", json={"code": "pcs", "name": "Pieces", "precision": 0}, headers=th
    )
    assert unit.status_code == 201, unit.text
    product = api_client.post(
        "/api/v1/products",
        json={
            "category_id": category.json()["id"],
            "name": "Widget",
            "attributes": {},
            "variants": [
                {"sku": "SKU-REC", "unit_id": unit.json()["id"], "cost_price": "1", "sale_price": "2"}
            ],
        },
        headers=th,
    )
    assert product.status_code == 201, product.text
    variant_id = product.json()["variants"][0]["id"]
    wh1 = api_client.post("/api/v1/warehouses", json={"code": "REC-1", "name": "Main"}, headers=th)
    assert wh1.status_code == 201, wh1.text
    wh2 = api_client.post("/api/v1/warehouses", json={"code": "REC-2", "name": "Depot"}, headers=th)
    assert wh2.status_code == 201, wh2.text

    opened = api_client.post(
        ADJUSTMENTS,
        json={
            "reason": "opening_balance",
            "lines": [{"variant_id": variant_id, "warehouse_id": wh1.json()["id"], "quantity": "10"}],
        },
        headers={**th, "Idempotency-Key": "rec-k1"},
    )
    assert opened.status_code == 201, opened.text
    moved = api_client.post(
        TRANSFERS,
        json={
            "source_warehouse_id": wh1.json()["id"],
            "destination_warehouse_id": wh2.json()["id"],
            "lines": [{"variant_id": variant_id, "quantity": "4"}],
        },
        headers={**th, "Idempotency-Key": "rec-k2"},
    )
    assert moved.status_code == 201, moved.text
    return org.json()["id"]


class TestReconciliation:
    def test_passes_after_stock_operations(self, api_client: TestClient) -> None:
        seed_stock(api_client, "ok1")
        assert reconcile_main() == 0

    def test_detects_deliberately_diverged_balance(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        org_id = seed_stock(api_client, "div1")
        conn = test_db_connection
        conn.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_id})
        # Test-only manipulation: bend one balance away from its movement sum.
        conn.execute(text("UPDATE inventory_levels SET on_hand = on_hand + 1"))
        conn.commit()
        try:
            assert reconcile_main() == 1
        finally:
            # Repair so the shared disposable test database stays consistent.
            conn.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_id})
            conn.execute(text("UPDATE inventory_levels SET on_hand = on_hand - 1"))
            conn.commit()
        assert reconcile_main() == 0