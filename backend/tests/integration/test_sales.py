"""Phase 5 sales integration tests (tasks 5.3 verify + 5.5 checks).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- create -> draft and confirm leave balances and movements untouched
- invalid transitions -> 409 invalid_state; cancel of a fulfilled order -> 409
- partial fulfillment across multiple postings (partially_fulfilled -> fulfilled)
- over-ship -> 409 over_ship with outstanding detail, nothing recorded
- insufficient stock rejects the WHOLE fulfillment (available detail, no
  partial deduction: no movement, no fulfillment row, no quantity change)
- duplicate fulfillment prevention (idempotent replay / key conflict / 422)
- price snapshot immutability against a later variant price change
- validation: variant not on order, archived warehouse, cross-tenant -> 404
- permission surface (so.write / fulfill.post / orders.read)
- cumulative fulfilled respects the ordered bound (CHECK backstop, 5.5)
- fulfillment <-> movement reference integrity (5.5)
"""
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
SO = "/api/v1/sales-orders"
ADJUSTMENTS = "/api/v1/inventory/adjustments"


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


def invite_member(client: TestClient, owner_headers: dict, org: dict, email: str, role: str) -> dict:
    invitation = client.post(
        f"{ORG}/{org['id']}/invitations",
        json={"email": email, "role": role},
        headers=tenant_headers(owner_headers, org),
    )
    assert invitation.status_code == 201, invitation.text
    member = register(client, email)
    accepted = client.post(
        "/api/v1/invitations/accept", json={"token": invitation.json()["token"]}, headers=auth_headers(member)
    )
    assert accepted.status_code == 201, accepted.text
    return tenant_headers(auth_headers(member), org)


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


def orders_owner(client: TestClient, suffix: str):
    """Owner + org + variant + warehouse + supplier + customer, ready for order ops."""
    headers, org = owner_with_org(client, f"sord-{suffix}@example.com", f"SOrg {suffix}")
    th = tenant_headers(headers, org)
    category = make_category(client, th, f"Cat {suffix}")
    unit = make_unit(client, th)
    product = make_product(client, th, category["id"], unit["id"], f"Item {suffix}", f"SOR-{suffix}")
    variant_id = product["variants"][0]["id"]
    warehouse = make_warehouse(client, th, f"SWH-{suffix}", f"Depot {suffix}")
    supplier = client.post("/api/v1/suppliers", json={"name": f"Supplier {suffix}"}, headers=th)
    assert supplier.status_code == 201, supplier.text
    customer = client.post("/api/v1/customers", json={"name": f"Customer {suffix}"}, headers=th)
    assert customer.status_code == 201, customer.text
    return headers, org, th, category, unit, variant_id, warehouse, supplier.json(), customer.json()


def db_scalar(conn: Connection, org_id: str, sql: str):
    """Inspect tenant tables as the runtime role under an explicit context."""
    conn.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_id})
    return conn.execute(text(sql)).scalar_one()


def so_line(variant_id: str, ordered: str, unit_price: str) -> dict:
    return {"variant_id": variant_id, "ordered_quantity": ordered, "unit_price": unit_price}


def ff_line(variant_id: str, quantity: str) -> dict:
    return {"variant_id": variant_id, "quantity": quantity}


def create_so(client: TestClient, th: dict, customer_id: str, lines: list, reference: str | None = None):
    payload = {"customer_id": customer_id, "lines": lines}
    if reference is not None:
        payload["reference"] = reference
    return client.post(SO, json=payload, headers=th)


def fulfill(client: TestClient, th: dict, order_id: str, warehouse_id: str, lines: list, key: str):
    payload = {"warehouse_id": warehouse_id, "lines": lines}
    return client.post(f"{SO}/{order_id}/fulfill", json=payload, headers={**th, "Idempotency-Key": key})


def adjust(client: TestClient, th: dict, variant_id: str, warehouse_id: str, quantity: str, key: str):
    line = {"variant_id": variant_id, "warehouse_id": warehouse_id, "quantity": quantity}
    payload = {"reason": "opening_balance", "lines": [line]}
    return client.post(ADJUSTMENTS, json=payload, headers={**th, "Idempotency-Key": key})


def seed_stock(client: TestClient, th: dict, variant_id: str, warehouse_id: str, quantity: str, suffix: str):
    response = adjust(client, th, variant_id, warehouse_id, quantity, key=f"seed-{suffix}")
    assert response.status_code == 201, response.text


class TestLifecycle:
    def test_create_and_confirm_leave_stock_untouched(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, _, _, variant_id, _, _, customer = orders_owner(api_client, "so1")
        response = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "25.0000")])
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "draft"
        assert body["customer_name"] == "Customer so1"
        assert body["currency"] == "USD"
        assert body["lines"][0]["ordered_quantity"] == "10.000000"
        assert body["lines"][0]["unit_price"] == "25.0000"
        assert body["lines"][0]["fulfilled_quantity"] == "0.000000"
        assert body["lines"][0]["outstanding_quantity"] == "10.000000"
        # Creation records no stock at all (spec 5.9.1(1)).
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM inventory_levels") == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 0
        confirmed = api_client.post(f"{SO}/{body['id']}/confirm", headers=th)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == "confirmed"
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 0

    def test_invalid_transitions_409(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so2")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        again = api_client.post(f"{SO}/{order['id']}/confirm", headers=th)
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "invalid_state"
        cancelled = api_client.post(f"{SO}/{order['id']}/cancel", headers=th)
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        for action in ("confirm", "cancel"):
            response = api_client.post(f"{SO}/{order['id']}/{action}", headers=th)
            assert response.status_code == 409, action
            assert response.json()["error"]["code"] == "invalid_state"
        # Fulfilling against a draft and against a cancelled order -> 409.
        draft = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        draft_fulfill = fulfill(api_client, th, draft["id"], warehouse["id"], [ff_line(variant_id, "1")], "k-draft")
        assert draft_fulfill.status_code == 409
        assert draft_fulfill.json()["error"]["code"] == "invalid_state"
        cancelled_fulfill = fulfill(
            api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "1")], "k-cancel"
        )
        assert cancelled_fulfill.status_code == 409
        assert cancelled_fulfill.json()["error"]["code"] == "invalid_state"

    def test_cancel_from_draft_and_confirmed(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, _, customer = orders_owner(api_client, "so3")
        draft = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{draft['id']}/cancel", headers=th).json()["status"] == "cancelled"
        confirmed = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{confirmed['id']}/confirm", headers=th).status_code == 200
        assert api_client.post(f"{SO}/{confirmed['id']}/cancel", headers=th).json()["status"] == "cancelled"

    def test_list_and_get(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, _, customer = orders_owner(api_client, "so4")
        first = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")], reference="SO-1").json()
        second = create_so(api_client, th, customer["id"], [so_line(variant_id, "3", "9.0000")]).json()
        assert api_client.post(f"{SO}/{second['id']}/confirm", headers=th).status_code == 200
        listing = api_client.get(SO, headers=th)
        assert listing.status_code == 200, listing.text
        body = listing.json()
        assert body["total"] == 2
        assert {item["status"] for item in body["items"]} == {"draft", "confirmed"}
        assert all(item["line_count"] == 1 and item["customer_name"] == "Customer so4" for item in body["items"])
        filtered = api_client.get(SO, params={"status": "confirmed"}, headers=th).json()
        assert filtered["total"] == 1 and filtered["items"][0]["id"] == second["id"]
        by_customer = api_client.get(SO, params={"customerId": customer["id"]}, headers=th).json()
        assert by_customer["total"] == 2
        detail = api_client.get(f"{SO}/{first['id']}", headers=th)
        assert detail.status_code == 200
        assert detail.json()["reference"] == "SO-1"


class TestFulfillments:
    def test_partial_fulfillment_across_multiple_postings(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so5")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so5")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        first = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "4")], "k-1")
        assert first.status_code == 201, first.text
        assert first.json()["order_status"] == "partially_fulfilled"
        assert first.json()["lines"][0]["on_hand"] == "6.000000"
        assert first.json()["lines"][0]["outstanding_quantity"] == "6.000000"
        detail = api_client.get(f"{SO}/{order['id']}", headers=th).json()
        assert detail["status"] == "partially_fulfilled"
        assert detail["lines"][0]["fulfilled_quantity"] == "4.000000"
        second = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "6")], "k-2")
        assert second.status_code == 201, second.text
        assert second.json()["order_status"] == "fulfilled"
        assert second.json()["lines"][0]["on_hand"] == "0.000000"
        assert api_client.get(f"{SO}/{order['id']}", headers=th).json()["status"] == "fulfilled"
        # Fully fulfilled -> no further fulfillment allowed.
        third = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "1")], "k-3")
        assert third.status_code == 409
        assert third.json()["error"]["code"] == "invalid_state"
        # 1 seed movement + 2 fulfillment movements.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 3
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "0.000000"

    def test_cancel_of_fulfilled_order_409(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so6")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so6")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        full = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "5")], "k-full")
        assert full.status_code == 201, full.text
        response = api_client.post(f"{SO}/{order['id']}/cancel", headers=th)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "fulfillment_exists"
        # Even a partial fulfillment blocks cancellation.
        partial = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{partial['id']}/confirm", headers=th).status_code == 200
        part = fulfill(api_client, th, partial["id"], warehouse["id"], [ff_line(variant_id, "2")], "k-part")
        assert part.status_code == 201, part.text
        assert api_client.post(f"{SO}/{partial['id']}/cancel", headers=th).status_code == 409

    def test_over_ship_rejected_nothing_recorded(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so7")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so7")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        response = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "6")], "k-over")
        assert response.status_code == 409
        error = response.json()["error"]
        assert error["code"] == "over_ship"
        assert error["details"][0]["outstanding"] == "5.000000"
        assert error["details"][0]["requested"] == "6"
        # Nothing recorded: only the seed movement, no fulfillment, no quantity change.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 1
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM fulfillments") == 0
        fulfilled = db_scalar(test_db_connection, org["id"], "SELECT fulfilled_quantity FROM sales_order_items")
        assert str(fulfilled) == "0.000000"

    def test_duplicate_variant_lines_rejected_nothing_recorded(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        """Regression (pre-production review BLK-1): duplicate variant lines in one
        fulfillment each passed the per-line outstanding check against the same stale
        fulfilled_quantity (6+6 vs 10 passed) and the second UPDATE overwrote the
        first — stock said 12 deducted while the order said 6. Must be a 422 before
        any write."""
        _, org, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so-dup")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so-dup")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        response = fulfill(
            api_client, th, order["id"], warehouse["id"],
            [ff_line(variant_id, "6"), ff_line(variant_id, "6")], "k-dup",
        )
        assert response.status_code == 422
        error = response.json()["error"]
        assert "duplicate variant" in error["message"]
        assert error["details"][0]["field"] == "lines"
        # Nothing recorded: only the seed movement, no fulfillment, no deduction.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 1
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM fulfillments") == 0
        fulfilled = db_scalar(test_db_connection, org["id"], "SELECT fulfilled_quantity FROM sales_order_items")
        assert str(fulfilled) == "0.000000"
        # A valid single-line fulfillment still works afterwards.
        ok = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "10")], "k-dup-ok")
        assert ok.status_code == 201, ok.text

    def test_cumulative_fulfilled_respects_ordered_bound(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        """5.5: cumulative fulfilled can never exceed ordered (CHECK backstop)."""
        _, org, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so8")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so8")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        first = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "4")], "k-a")
        assert first.status_code == 201, first.text
        # 4 + 7 would exceed the ordered 10 -> rejected before any write.
        response = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "7")], "k-b")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "over_ship"
        assert response.json()["error"]["details"][0]["outstanding"] == "6.000000"
        # The exact remainder is accepted and lands exactly on the bound.
        rest = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "6")], "k-c")
        assert rest.status_code == 201, rest.text
        row = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT fulfilled_quantity = ordered_quantity FROM sales_order_items",
        )
        assert row is True


class TestInsufficientStock:
    def test_insufficient_stock_rejects_whole_fulfillment(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        """No partial deduction: nothing is recorded when any line lacks stock."""
        _, org, th, category, unit, variant_a, warehouse, _, customer = orders_owner(api_client, "so9")
        product_b = make_product(api_client, th, category["id"], unit["id"], "Other Item", "SOR-OTHER")
        variant_b = product_b["variants"][0]["id"]
        seed_stock(api_client, th, variant_a, warehouse["id"], "5", "so9")  # variant_b stays at zero
        order = create_so(
            api_client, th, customer["id"], [so_line(variant_a, "3", "9.0000"), so_line(variant_b, "1", "9.0000")]
        ).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        response = fulfill(
            api_client,
            th,
            order["id"],
            warehouse["id"],
            [ff_line(variant_a, "3"), ff_line(variant_b, "1")],
            "k-short",
        )
        assert response.status_code == 409
        error = response.json()["error"]
        assert error["code"] == "insufficient_stock"
        assert any(detail["available"] == "0.000000" for detail in error["details"])
        # Whole rollback: only the seed movement, no fulfillment rows, no deduction.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 1
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM fulfillments") == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM fulfillment_items") == 0
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "5.000000"
        detail = api_client.get(f"{SO}/{order['id']}", headers=th).json()
        assert all(line["fulfilled_quantity"] == "0.000000" for line in detail["lines"])


class TestIdempotency:
    def test_replay_does_not_double_deduction(self, api_client: TestClient, test_db_connection: Connection) -> None:
        _, org, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so10")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so10")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        first = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "4")], "k-replay")
        assert first.status_code == 201, first.text
        second = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "4")], "k-replay")
        assert second.status_code == 200
        assert second.json() == first.json()
        # 1 seed + 1 fulfillment movement — the replay applied nothing.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 2
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "6.000000"

    def test_same_key_different_fingerprint_conflict(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so11")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so11")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        first = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "4")], "k-conf")
        assert first.status_code == 201, first.text
        conflict = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "6")], "k-conf")
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "idempotency_key_conflict"

    def test_missing_key_rejected(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so12")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        payload = {"warehouse_id": warehouse["id"], "lines": [ff_line(variant_id, "4")]}
        response = api_client.post(f"{SO}/{order['id']}/fulfill", json=payload, headers=th)
        assert response.status_code == 422


class TestValidation:
    def test_price_snapshot_immutability(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, _, customer = orders_owner(api_client, "so13")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "25.0000")]).json()
        patched = api_client.patch(f"/api/v1/variants/{variant_id}", json={"sale_price": "99.0000"}, headers=th)
        assert patched.status_code == 200, patched.text
        detail = api_client.get(f"{SO}/{order['id']}", headers=th).json()
        assert detail["lines"][0]["unit_price"] == "25.0000"

    def test_variant_not_on_order_rejected(self, api_client: TestClient) -> None:
        _, _, th, category, unit, variant_id, warehouse, _, customer = orders_owner(api_client, "so14")
        product_b = make_product(api_client, th, category["id"], unit["id"], "Other Item", "SOR-OTHER")
        other_variant = product_b["variants"][0]["id"]
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        response = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(other_variant, "1")], "k-off")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "variant_not_on_order"

    def test_archived_warehouse_rejected(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, _, customer = orders_owner(api_client, "so15")
        archived = make_warehouse(api_client, th, "WH-OLD", "Old depot")
        assert api_client.post(f"/api/v1/warehouses/{archived['id']}/archive", headers=th).status_code == 204
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        response = fulfill(api_client, th, order["id"], archived["id"], [ff_line(variant_id, "1")], "k-old")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "warehouse_inactive"

    def test_cross_tenant_references_404(self, api_client: TestClient) -> None:
        _, _, th_a, _, _, variant_a, _, _, customer_a = orders_owner(api_client, "so16a")
        _, _, th_b, _, _, variant_b, wh_b, _, customer_b = orders_owner(api_client, "so16b")
        order_a = create_so(api_client, th_a, customer_a["id"], [so_line(variant_a, "5", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order_a['id']}/confirm", headers=th_a).status_code == 200
        # B cannot read or act on A's order.
        assert api_client.get(f"{SO}/{order_a['id']}", headers=th_b).status_code == 404
        stolen = fulfill(api_client, th_b, order_a["id"], wh_b["id"], [ff_line(variant_b, "1")], "k-steal")
        assert stolen.status_code == 404
        # A referencing B's customer or warehouse -> 404 (never revealed).
        assert create_so(api_client, th_a, customer_b["id"], [so_line(variant_a, "5", "9.0000")]).status_code == 404
        stolen_wh = fulfill(api_client, th_a, order_a["id"], wh_b["id"], [ff_line(variant_a, "1")], "k-wh")
        assert stolen_wh.status_code == 404

    def test_create_validation(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, _, customer = orders_owner(api_client, "so17")
        # Duplicate variant in lines -> 422.
        duplicate = create_so(
            api_client, th, customer["id"], [so_line(variant_id, "5", "9.0000"), so_line(variant_id, "3", "9.0000")]
        )
        assert duplicate.status_code == 422
        # Empty lines -> 422.
        assert create_so(api_client, th, customer["id"], []).status_code == 422
        # Quantity scale beyond 6 places -> 422.
        deep = create_so(api_client, th, customer["id"], [so_line(variant_id, "1.1234567", "9.0000")])
        assert deep.status_code == 422
        # Price scale beyond 4 places -> 422.
        deep_price = create_so(api_client, th, customer["id"], [so_line(variant_id, "1", "9.00001")])
        assert deep_price.status_code == 422


class TestPermissionSurface:
    def test_role_matrix(self, api_client: TestClient) -> None:
        headers, org, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "soperm")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "soperm")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "8", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        viewer = invite_member(api_client, headers, org, "so-viewer@example.com", "viewer")
        assert create_so(api_client, viewer, customer["id"], [so_line(variant_id, "1", "1.0000")]).status_code == 403
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=viewer).status_code == 403
        viewer_fulfill = fulfill(api_client, viewer, order["id"], warehouse["id"], [ff_line(variant_id, "1")], "kv")
        assert viewer_fulfill.status_code == 403
        # orders.read is universal: viewer lists and reads.
        assert api_client.get(SO, headers=viewer).status_code == 200
        assert api_client.get(f"{SO}/{order['id']}", headers=viewer).status_code == 200
        # warehouse_staff: no so.write, yes fulfill.post.
        wh_staff = invite_member(api_client, headers, org, "so-wh@example.com", "warehouse_staff")
        assert create_so(api_client, wh_staff, customer["id"], [so_line(variant_id, "1", "1.0000")]).status_code == 403
        wh_fulfill = fulfill(api_client, wh_staff, order["id"], warehouse["id"], [ff_line(variant_id, "2")], "kw")
        assert wh_fulfill.status_code == 201, wh_fulfill.text
        # sales_staff: so.write + fulfill.post.
        sales_staff = invite_member(api_client, headers, org, "so-sales@example.com", "sales_staff")
        own = create_so(api_client, sales_staff, customer["id"], [so_line(variant_id, "1", "1.0000")])
        assert own.status_code == 201, own.text
        assert api_client.post(f"{SO}/{own.json()['id']}/confirm", headers=sales_staff).status_code == 200
        sales_fulfill = fulfill(api_client, sales_staff, order["id"], warehouse["id"], [ff_line(variant_id, "2")], "ks")
        assert sales_fulfill.status_code == 201, sales_fulfill.text
        # purchasing_staff: neither so.write nor fulfill.post.
        pur_staff = invite_member(api_client, headers, org, "so-pur@example.com", "purchasing_staff")
        assert create_so(api_client, pur_staff, customer["id"], [so_line(variant_id, "1", "1.0000")]).status_code == 403
        pur_fulfill = fulfill(api_client, pur_staff, order["id"], warehouse["id"], [ff_line(variant_id, "1")], "kp")
        assert pur_fulfill.status_code == 403


class TestReferenceIntegrity:
    def test_fulfillment_movement_reference_integrity(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        """5.5: every fulfillment movement references a real fulfillment and vice versa."""
        _, org, th, _, _, variant_id, warehouse, _, customer = orders_owner(api_client, "so18")
        seed_stock(api_client, th, variant_id, warehouse["id"], "10", "so18")
        order = create_so(api_client, th, customer["id"], [so_line(variant_id, "10", "9.0000")]).json()
        assert api_client.post(f"{SO}/{order['id']}/confirm", headers=th).status_code == 200
        first = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "4")], "k-1")
        assert first.status_code == 201, first.text
        second = fulfill(api_client, th, order["id"], warehouse["id"], [ff_line(variant_id, "6")], "k-2")
        assert second.status_code == 201, second.text
        orphan_movements = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT count(*) FROM stock_movements m WHERE m.type = 'fulfillment' AND ("
            " m.reference_type <> 'fulfillment' OR m.quantity >= 0 OR"
            " NOT EXISTS (SELECT 1 FROM fulfillments f WHERE f.organization_id = m.organization_id"
            "            AND f.id = m.reference_id))",
        )
        assert orphan_movements == 0
        orphan_fulfillments = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT count(*) FROM fulfillments f WHERE NOT EXISTS ("
            " SELECT 1 FROM stock_movements m WHERE m.organization_id = f.organization_id"
            " AND m.type = 'fulfillment' AND m.reference_id = f.id)",
        )
        assert orphan_fulfillments == 0
        unmatched_items = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT count(*) FROM fulfillment_items fi WHERE NOT EXISTS ("
            " SELECT 1 FROM fulfillments f"
            " JOIN sales_order_items soi ON soi.id = fi.order_item_id"
            "      AND soi.organization_id = fi.organization_id"
            " JOIN stock_movements m ON m.reference_id = f.id"
            "      AND m.organization_id = f.organization_id"
            "      AND m.variant_id = soi.variant_id AND m.warehouse_id = f.warehouse_id"
            "      AND m.quantity = -fi.quantity"
            " WHERE f.id = fi.fulfillment_id AND f.organization_id = fi.organization_id)",
        )
        assert unmatched_items == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM fulfillment_items") == 2