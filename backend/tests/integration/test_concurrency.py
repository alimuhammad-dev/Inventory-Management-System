"""Phase 4 concurrency and safety tests (tasks 4.6 verify).

Real threads against the disposable real PostgreSQL test database. The stock
endpoints are sync ``def``, so FastAPI dispatches each request to the anyio
threadpool: concurrent TestClient requests genuinely overlap at the database
with separate sessions and separate transactions.

Every scenario is deterministic despite the threads — FOR UPDATE serializes
the racers, so the assertions hold for any interleaving (no flaky concurrency):
- concurrent deductions serialize with no lost updates; oversubscription
  rejects exactly the excess with 409 insufficient_stock
- the first-ever balance upsert race creates exactly one row
- opposite multi-warehouse transfers are deadlock-free (deterministic lock
  order) and a transfer mesh conserves total stock
- one idempotency key raced by many threads is applied exactly once
- a failed operation leaves no audit row (full rollback)
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
ADJUSTMENTS = "/api/v1/inventory/adjustments"
TRANSFERS = "/api/v1/inventory/transfers"


def run_concurrently(jobs):
    """Run callables in real threads, released simultaneously by a barrier.

    The barrier maximizes overlap; each future is checked so an exception or
    a broken barrier (stuck test) fails loudly instead of hanging.
    """
    barrier = threading.Barrier(len(jobs))

    def run(job):
        barrier.wait(timeout=30)
        return job()

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [pool.submit(run, job) for job in jobs]
        return [future.result() for future in futures]


def register(client: TestClient, email: str):
    return client.post(f"{AUTH}/register", json={"email": email, "password": "GoodPass1234"})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def owner_with_org(client: TestClient, email: str, name: str):
    owner = register(client, email)
    headers = auth_headers(owner)
    response = client.post(ORG, json={"name": name, "currency": "USD", "timezone": "UTC"}, headers=headers)
    assert response.status_code == 201, response.text
    return headers, response.json()


def tenant_headers(headers: dict, org: dict) -> dict:
    return {**headers, "X-Organization-Id": org["id"]}


def make_category(client: TestClient, th: dict, name: str) -> dict:
    response = client.post("/api/v1/categories", json={"name": name}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_unit(client: TestClient, th: dict) -> dict:
    response = client.post("/api/v1/units", json={"code": "pcs", "name": "Pieces", "precision": 0}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_product(client: TestClient, th: dict, category_id: str, unit_id: str, name: str, sku: str) -> dict:
    response = client.post(
        "/api/v1/products",
        json={
            "category_id": category_id,
            "name": name,
            "attributes": {},
            "variants": [{"sku": sku, "unit_id": unit_id, "cost_price": "10.0000", "sale_price": "25.0000"}],
        },
        headers=th,
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_warehouse(client: TestClient, th: dict, code: str, name: str) -> dict:
    response = client.post("/api/v1/warehouses", json={"code": code, "name": name}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def stock_owner(client: TestClient, suffix: str):
    """Owner + org + one variant + two active warehouses, ready for stock ops."""
    headers, org = owner_with_org(client, f"conc-{suffix}@example.com", f"Conc Org {suffix}")
    th = tenant_headers(headers, org)
    category = make_category(client, th, f"Root {suffix}")
    unit = make_unit(client, th)
    product = make_product(client, th, category["id"], unit["id"], f"Widget {suffix}", f"SKU-{suffix}")
    variant_id = product["variants"][0]["id"]
    wh1 = make_warehouse(client, th, f"WH-{suffix}-1", f"Main {suffix}")
    wh2 = make_warehouse(client, th, f"WH-{suffix}-2", f"Satellite {suffix}")
    return headers, org, th, variant_id, wh1, wh2


def adjust(
    client: TestClient,
    th: dict,
    variant_id: str,
    warehouse_id: str,
    quantity: str,
    key: str,
    reason: str = "correction",
):
    payload = {"reason": reason, "lines": [{"variant_id": variant_id, "warehouse_id": warehouse_id, "quantity": quantity}]}
    return client.post(ADJUSTMENTS, json=payload, headers={**th, "Idempotency-Key": key})


def transfer(client: TestClient, th: dict, source: str, destination: str, variant_id: str, quantity: str, key: str):
    payload = {
        "source_warehouse_id": source,
        "destination_warehouse_id": destination,
        "lines": [{"variant_id": variant_id, "quantity": quantity}],
    }
    return client.post(TRANSFERS, json=payload, headers={**th, "Idempotency-Key": key})


def db_scalar(conn: Connection, org_id: str, sql: str):
    """Inspect tenant tables as the runtime role under an explicit context."""
    conn.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_id})
    return conn.execute(text(sql)).scalar_one()


class TestConcurrentDeduction:
    def test_serialized_no_lost_updates(self, api_client: TestClient, test_db_connection: Connection) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "ser1")
        assert adjust(api_client, th, variant_id, wh1["id"], "10", key="k-open", reason="opening_balance").status_code == 201
        jobs = [
            lambda i=i: adjust(api_client, th, variant_id, wh1["id"], "-1", key=f"k-{i}")
            for i in range(8)
        ]
        responses = run_concurrently(jobs)
        assert all(r.status_code == 201 for r in responses), [r.status_code for r in responses]
        # Every deduction applied exactly once: 10 - 8 = 2 (a lost update would leave more).
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "2.000000"
        movements = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements")
        assert movements == 9

    def test_oversubscribed_rejects_exactly_the_excess(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "over1")
        assert adjust(api_client, th, variant_id, wh1["id"], "5", key="k-open", reason="opening_balance").status_code == 201
        jobs = [
            lambda i=i: adjust(api_client, th, variant_id, wh1["id"], "-1", key=f"k-{i}")
            for i in range(10)
        ]
        responses = run_concurrently(jobs)
        statuses = sorted(r.status_code for r in responses)
        # Five win the race in serialized order; the rest see the drained balance.
        assert statuses == [201] * 5 + [409] * 5
        for response in responses:
            if response.status_code == 409:
                assert response.json()["error"]["code"] == "insufficient_stock"
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "0.000000"
        movements = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements")
        assert movements == 6

    def test_first_ever_adjustments_upsert_exactly_one_row(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "ups1")
        jobs = [
            lambda i=i: adjust(api_client, th, variant_id, wh1["id"], "1", key=f"k-{i}", reason="opening_balance")
            for i in range(8)
        ]
        responses = run_concurrently(jobs)
        assert all(r.status_code == 201 for r in responses), [r.status_code for r in responses]
        levels = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM inventory_levels")
        assert levels == 1
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "8.000000"


class TestConcurrentTransfers:
    def test_opposite_transfers_deadlock_free(self, api_client: TestClient, test_db_connection: Connection) -> None:
        _, org, th, variant_id, wh1, wh2 = stock_owner(api_client, "dl1")
        assert adjust(api_client, th, variant_id, wh1["id"], "10", key="k-a", reason="opening_balance").status_code == 201
        assert adjust(api_client, th, variant_id, wh2["id"], "10", key="k-b", reason="opening_balance").status_code == 201
        jobs = [
            lambda: transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "4", key="k-t1"),
            lambda: transfer(api_client, th, wh2["id"], wh1["id"], variant_id, "3", key="k-t2"),
        ]
        responses = run_concurrently(jobs)
        # Both lock the same sorted pair set, so no deadlock and no 503 retry exhaustion.
        assert all(r.status_code == 201 for r in responses), [r.status_code for r in responses]
        test_db_connection.execute(
            text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org["id"]}
        )
        by_wh = {
            str(row.warehouse_id): row.on_hand
            for row in test_db_connection.execute(
                text("SELECT warehouse_id, on_hand FROM inventory_levels WHERE variant_id = :vid"),
                {"vid": variant_id},
            ).all()
        }
        assert by_wh[wh1["id"]] == Decimal("9")
        assert by_wh[wh2["id"]] == Decimal("11")

    def test_transfer_mesh_conserves_total_stock(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, wh2 = stock_owner(api_client, "mesh1")
        wh3 = make_warehouse(api_client, th, "WH-mesh1-3", "Third")
        for i, warehouse in enumerate((wh1, wh2, wh3)):
            opened = adjust(api_client, th, variant_id, warehouse["id"], "10", key=f"k-open-{i}", reason="opening_balance")
            assert opened.status_code == 201, opened.text
        pairs = [(wh1, wh2), (wh2, wh1), (wh1, wh3), (wh3, wh1), (wh2, wh3), (wh3, wh2)]
        jobs = [
            lambda src=src["id"], dst=dst["id"], i=i: transfer(api_client, th, src, dst, variant_id, "2", key=f"k-mesh-{i}")
            for i, (src, dst) in enumerate(pairs)
        ]
        responses = run_concurrently(jobs)
        assert all(r.status_code == 201 for r in responses), [r.status_code for r in responses]
        total = db_scalar(test_db_connection, org["id"], "SELECT SUM(on_hand) FROM inventory_levels")
        assert total == Decimal("30")
        negatives = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM inventory_levels WHERE on_hand < 0")
        assert negatives == 0


class TestConcurrentIdempotency:
    def test_same_key_raced_by_many_applied_exactly_once(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "idem1")
        jobs = [
            lambda: adjust(api_client, th, variant_id, wh1["id"], "3", key="k-same", reason="opening_balance")
            for _ in range(6)
        ]
        responses = run_concurrently(jobs)
        statuses = [r.status_code for r in responses]
        # Exactly one creation; the others replay (200) or hit the in-flight window (409).
        assert statuses.count(201) == 1, statuses
        assert set(statuses) <= {200, 201, 409}, statuses
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "3.000000"
        movements = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements")
        assert movements == 1
        headers = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_adjustments")
        assert headers == 1


class TestFullRollback:
    def test_failed_operation_leaves_no_audit(self, api_client: TestClient, test_db_connection: Connection) -> None:
        _, org, th, variant_id, wh1, wh2 = stock_owner(api_client, "roll1")
        assert adjust(api_client, th, variant_id, wh1["id"], "5", key="k1", reason="opening_balance").status_code == 201
        before = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM audit_logs")
        rejected = transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "8", key="k2")
        assert rejected.status_code == 409
        after = db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM audit_logs")
        assert after == before