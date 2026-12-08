"""Phase 5 purchasing integration tests (tasks 5.1/5.2 verify + 5.5 checks).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- create -> draft and submit leave balances and movements untouched (5.1)
- invalid transitions -> 409 invalid_state; cancel of a received order -> 409
- partial receipts across multiple postings (partially_received -> received)
- over-receipt -> 409 over_receipt with outstanding detail, nothing recorded
- idempotent replay does not double stock; same key + different body -> 409
- cost snapshot unaffected by a later variant cost change (5.2)
- validation: variant not on order, archived warehouse, cross-tenant -> 404
- permission surface (po.write / receive.post / orders.read)
- cumulative received respects the ordered bound (CHECK backstop, 5.5)
- receipt <-> movement reference integrity (5.5)
"""
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
PO = "/api/v1/purchase-orders"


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
    headers, org = owner_with_org(client, f"ord-{suffix}@example.com", f"Ord Org {suffix}")
    th = tenant_headers(headers, org)
    category = make_category(client, th, f"Cat {suffix}")
    unit = make_unit(client, th)
    product = make_product(client, th, category["id"], unit["id"], f"Item {suffix}", f"ORD-{suffix}")
    variant_id = product["variants"][0]["id"]
    warehouse = make_warehouse(client, th, f"OWH-{suffix}", f"Depot {suffix}")
    supplier = client.post("/api/v1/suppliers", json={"name": f"Supplier {suffix}"}, headers=th)
    assert supplier.status_code == 201, supplier.text
    customer = client.post("/api/v1/customers", json={"name": f"Customer {suffix}"}, headers=th)
    assert customer.status_code == 201, customer.text
    return headers, org, th, category, unit, variant_id, warehouse, supplier.json(), customer.json()


def db_scalar(conn: Connection, org_id: str, sql: str):
    """Inspect tenant tables as the runtime role under an explicit context."""
    conn.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_id})
    return conn.execute(text(sql)).scalar_one()


def po_line(variant_id: str, ordered: str, unit_cost: str) -> dict:
    return {"variant_id": variant_id, "ordered_quantity": ordered, "unit_cost": unit_cost}


def rc_line(variant_id: str, quantity: str) -> dict:
    return {"variant_id": variant_id, "quantity": quantity}


def create_po(client: TestClient, th: dict, supplier_id: str, lines: list, reference: str | None = None):
    payload = {"supplier_id": supplier_id, "lines": lines}
    if reference is not None:
        payload["reference"] = reference
    return client.post(PO, json=payload, headers=th)


def receive(client: TestClient, th: dict, order_id: str, warehouse_id: str, lines: list, key: str):
    payload = {"warehouse_id": warehouse_id, "lines": lines}
    return client.post(f"{PO}/{order_id}/receive", json=payload, headers={**th, "Idempotency-Key": key})


class TestLifecycle:
    def test_create_and_submit_leave_stock_untouched(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, _, _, variant_id, _, supplier, _ = orders_owner(api_client, "po1")
        response = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "10.0000")])
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "draft"
        assert body["supplier_name"] == "Supplier po1"
        assert body["currency"] == "USD"
        assert body["lines"][0]["ordered_quantity"] == "10.000000"
        assert body["lines"][0]["unit_cost"] == "10.0000"
        assert body["lines"][0]["received_quantity"] == "0.000000"
        assert body["lines"][0]["outstanding_quantity"] == "10.000000"
        # Creation records no stock at all (spec 5.8.1(1)).
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM inventory_levels") == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 0
        submitted = api_client.post(f"{PO}/{body['id']}/submit", headers=th)
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "submitted"
        # Submission still records no stock.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 0

    def test_invalid_transitions_409(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po2")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        # submit is only valid from draft.
        again = api_client.post(f"{PO}/{order['id']}/submit", headers=th)
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "invalid_state"
        cancelled = api_client.post(f"{PO}/{order['id']}/cancel", headers=th)
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        for action in ("submit", "cancel"):
            response = api_client.post(f"{PO}/{order['id']}/{action}", headers=th)
            assert response.status_code == 409, action
            assert response.json()["error"]["code"] == "invalid_state"
        # Receiving against a draft and against a cancelled order -> 409 (5.2).
        draft = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        draft_receive = receive(api_client, th, draft["id"], warehouse["id"], [rc_line(variant_id, "1")], "k-draft")
        assert draft_receive.status_code == 409
        assert draft_receive.json()["error"]["code"] == "invalid_state"
        cancelled_receive = receive(
            api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "1")], "k-cancel"
        )
        assert cancelled_receive.status_code == 409
        assert cancelled_receive.json()["error"]["code"] == "invalid_state"

    def test_cancel_from_draft_and_submitted(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, supplier, _ = orders_owner(api_client, "po3")
        draft = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{draft['id']}/cancel", headers=th).json()["status"] == "cancelled"
        submitted = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{submitted['id']}/submit", headers=th).status_code == 200
        assert api_client.post(f"{PO}/{submitted['id']}/cancel", headers=th).json()["status"] == "cancelled"

    def test_list_and_get(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, supplier, _ = orders_owner(api_client, "po4")
        first = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")], reference="PO-1").json()
        second = create_po(api_client, th, supplier["id"], [po_line(variant_id, "3", "2.0000")]).json()
        assert api_client.post(f"{PO}/{second['id']}/submit", headers=th).status_code == 200
        listing = api_client.get(PO, headers=th)
        assert listing.status_code == 200, listing.text
        body = listing.json()
        assert body["total"] == 2
        by_status = {item["status"] for item in body["items"]}
        assert by_status == {"draft", "submitted"}
        assert all(item["line_count"] == 1 and item["supplier_name"] == "Supplier po4" for item in body["items"])
        filtered = api_client.get(PO, params={"status": "submitted"}, headers=th).json()
        assert filtered["total"] == 1 and filtered["items"][0]["id"] == second["id"]
        by_supplier = api_client.get(PO, params={"supplierId": supplier["id"]}, headers=th).json()
        assert by_supplier["total"] == 2
        detail = api_client.get(f"{PO}/{first['id']}", headers=th)
        assert detail.status_code == 200
        assert detail.json()["reference"] == "PO-1"



class TestReceipts:
    def test_partial_receipts_across_multiple_postings(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po5")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "3.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        first = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "4")], "k-1")
        assert first.status_code == 201, first.text
        body = first.json()
        assert body["order_status"] == "partially_received"
        assert body["lines"][0]["on_hand"] == "4.000000"
        assert body["lines"][0]["outstanding_quantity"] == "6.000000"
        detail = api_client.get(f"{PO}/{order['id']}", headers=th).json()
        assert detail["status"] == "partially_received"
        assert detail["lines"][0]["received_quantity"] == "4.000000"
        second = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "6")], "k-2")
        assert second.status_code == 201, second.text
        assert second.json()["order_status"] == "received"
        assert second.json()["lines"][0]["on_hand"] == "10.000000"
        assert second.json()["lines"][0]["outstanding_quantity"] == "0.000000"
        assert api_client.get(f"{PO}/{order['id']}", headers=th).json()["status"] == "received"
        # Fully received -> no further receipt allowed.
        third = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "1")], "k-3")
        assert third.status_code == 409
        assert third.json()["error"]["code"] == "invalid_state"
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 2
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "10.000000"

    def test_cancel_of_received_order_409(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po6")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        full = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "5")], "k-full")
        assert full.status_code == 201, full.text
        response = api_client.post(f"{PO}/{order['id']}/cancel", headers=th)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "receipt_exists"
        # Even a partial receipt blocks cancellation.
        partial = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{partial['id']}/submit", headers=th).status_code == 200
        part = receive(api_client, th, partial["id"], warehouse["id"], [rc_line(variant_id, "2")], "k-part")
        assert part.status_code == 201, part.text
        assert api_client.post(f"{PO}/{partial['id']}/cancel", headers=th).status_code == 409

    def test_over_receipt_rejected_nothing_recorded(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po7")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        response = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "6")], "k-over")
        assert response.status_code == 409
        error = response.json()["error"]
        assert error["code"] == "over_receipt"
        assert error["details"][0]["outstanding"] == "5.000000"
        assert error["details"][0]["requested"] == "6"
        # Nothing recorded: no movement, no receipt, no quantity change.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM goods_receipts") == 0
        received = db_scalar(test_db_connection, org["id"], "SELECT received_quantity FROM purchase_order_items")
        assert str(received) == "0.000000"

    def test_duplicate_variant_lines_rejected_nothing_recorded(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        """Regression (pre-production review BLK-1): duplicate variant lines in one
        receipt each passed the per-line outstanding check against the same stale
        received_quantity (6+6 vs 10 passed) and the second UPDATE overwrote the
        first — stock said 12 while the order said 6. Must be a 422 before writes."""
        _, org, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po-dup")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        response = receive(
            api_client, th, order["id"], warehouse["id"],
            [rc_line(variant_id, "6"), rc_line(variant_id, "6")], "k-dup",
        )
        assert response.status_code == 422
        error = response.json()["error"]
        assert "duplicate variant" in error["message"]
        assert error["details"][0]["field"] == "lines"
        # Nothing recorded: no movement, no receipt, no quantity change.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM goods_receipts") == 0
        received = db_scalar(test_db_connection, org["id"], "SELECT received_quantity FROM purchase_order_items")
        assert str(received) == "0.000000"
        # A valid single-line receipt for the full ordered quantity still works.
        ok = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "10")], "k-dup-ok")
        assert ok.status_code == 201, ok.text

    def test_cumulative_received_respects_ordered_bound(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        """5.5: cumulative received can never exceed ordered (CHECK backstop)."""
        _, org, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po8")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        first = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "4")], "k-a")
        assert first.status_code == 201, first.text
        # 4 + 7 would exceed the ordered 10 -> rejected before any write.
        response = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "7")], "k-b")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "over_receipt"
        assert response.json()["error"]["details"][0]["outstanding"] == "6.000000"
        # The exact remainder is accepted and lands exactly on the bound.
        rest = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "6")], "k-c")
        assert rest.status_code == 201, rest.text
        row = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT received_quantity = ordered_quantity FROM purchase_order_items",
        )
        assert row is True


class TestIdempotency:
    def test_replay_does_not_double_stock(self, api_client: TestClient, test_db_connection: Connection) -> None:
        _, org, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po9")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        first = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "4")], "k-replay")
        assert first.status_code == 201, first.text
        second = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "4")], "k-replay")
        assert second.status_code == 200
        assert second.json() == first.json()
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 1
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "4.000000"

    def test_same_key_different_fingerprint_conflict(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po10")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        first = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "4")], "k-conf")
        assert first.status_code == 201, first.text
        conflict = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "6")], "k-conf")
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "idempotency_key_conflict"

    def test_missing_key_rejected(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po11")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        payload = {"warehouse_id": warehouse["id"], "lines": [rc_line(variant_id, "4")]}
        response = api_client.post(f"{PO}/{order['id']}/receive", json=payload, headers=th)
        assert response.status_code == 422


class TestValidation:
    def test_cost_snapshot_unaffected_by_later_cost_change(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, supplier, _ = orders_owner(api_client, "po12")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "10.0000")]).json()
        patched = api_client.patch(f"/api/v1/variants/{variant_id}", json={"cost_price": "99.0000"}, headers=th)
        assert patched.status_code == 200, patched.text
        detail = api_client.get(f"{PO}/{order['id']}", headers=th).json()
        assert detail["lines"][0]["unit_cost"] == "10.0000"

    def test_variant_not_on_order_rejected(self, api_client: TestClient) -> None:
        _, _, th, category, unit, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po13")
        product_b = make_product(api_client, th, category["id"], unit["id"], "Other Item", "ORD-OTHER")
        other_variant = product_b["variants"][0]["id"]
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        response = receive(api_client, th, order["id"], warehouse["id"], [rc_line(other_variant, "1")], "k-off")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "variant_not_on_order"

    def test_archived_warehouse_rejected(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, supplier, _ = orders_owner(api_client, "po14")
        archived = make_warehouse(api_client, th, "WH-OLD", "Old depot")
        assert api_client.post(f"/api/v1/warehouses/{archived['id']}/archive", headers=th).status_code == 204
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        response = receive(api_client, th, order["id"], archived["id"], [rc_line(variant_id, "1")], "k-old")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "warehouse_inactive"

    def test_cross_tenant_references_404(self, api_client: TestClient) -> None:
        _, _, th_a, _cat_a, _unit_a, variant_a, _wh_a, sup_a, _ = orders_owner(api_client, "po15a")
        _, _, th_b, _, _, variant_b, wh_b, sup_b, _ = orders_owner(api_client, "po15b")
        order_a = create_po(api_client, th_a, sup_a["id"], [po_line(variant_a, "5", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order_a['id']}/submit", headers=th_a).status_code == 200
        # B cannot read or act on A's order.
        assert api_client.get(f"{PO}/{order_a['id']}", headers=th_b).status_code == 404
        stolen = receive(api_client, th_b, order_a["id"], wh_b["id"], [rc_line(variant_b, "1")], "k-steal")
        assert stolen.status_code == 404
        # A referencing B's supplier or warehouse -> 404 (never revealed).
        assert create_po(api_client, th_a, sup_b["id"], [po_line(variant_a, "5", "2.0000")]).status_code == 404
        stolen_wh = receive(api_client, th_a, order_a["id"], wh_b["id"], [rc_line(variant_a, "1")], "k-wh")
        assert stolen_wh.status_code == 404

    def test_create_validation(self, api_client: TestClient) -> None:
        _, _, th, _, _, variant_id, _, supplier, _ = orders_owner(api_client, "po16")
        # Duplicate variant in lines -> 422.
        duplicate = create_po(
            api_client, th, supplier["id"], [po_line(variant_id, "5", "2.0000"), po_line(variant_id, "3", "2.0000")]
        )
        assert duplicate.status_code == 422
        # Empty lines -> 422.
        assert create_po(api_client, th, supplier["id"], []).status_code == 422
        # Quantity scale beyond 6 places -> 422.
        deep = create_po(api_client, th, supplier["id"], [po_line(variant_id, "1.1234567", "2.0000")])
        assert deep.status_code == 422
        # Cost scale beyond 4 places -> 422.
        deep_cost = create_po(api_client, th, supplier["id"], [po_line(variant_id, "1", "2.00001")])
        assert deep_cost.status_code == 422


class TestPermissionSurface:
    def test_role_matrix(self, api_client: TestClient) -> None:
        headers, org, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "poperm")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "8", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        viewer = invite_member(api_client, headers, org, "po-viewer@example.com", "viewer")
        assert create_po(api_client, viewer, supplier["id"], [po_line(variant_id, "1", "1.0000")]).status_code == 403
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=viewer).status_code == 403
        viewer_receive = receive(api_client, viewer, order["id"], warehouse["id"], [rc_line(variant_id, "1")], "kv")
        assert viewer_receive.status_code == 403
        # orders.read is universal: viewer lists and reads.
        assert api_client.get(PO, headers=viewer).status_code == 200
        assert api_client.get(f"{PO}/{order['id']}", headers=viewer).status_code == 200
        # warehouse_staff: no po.write, yes receive.post.
        wh_staff = invite_member(api_client, headers, org, "po-wh@example.com", "warehouse_staff")
        assert create_po(api_client, wh_staff, supplier["id"], [po_line(variant_id, "1", "1.0000")]).status_code == 403
        wh_receive = receive(api_client, wh_staff, order["id"], warehouse["id"], [rc_line(variant_id, "2")], "kw")
        assert wh_receive.status_code == 201, wh_receive.text
        # purchasing_staff: po.write + receive.post.
        pur_staff = invite_member(api_client, headers, org, "po-pur@example.com", "purchasing_staff")
        assert create_po(api_client, pur_staff, supplier["id"], [po_line(variant_id, "1", "1.0000")]).status_code == 201
        pur_receive = receive(api_client, pur_staff, order["id"], warehouse["id"], [rc_line(variant_id, "2")], "kp")
        assert pur_receive.status_code == 201, pur_receive.text
        # sales_staff: neither po.write nor receive.post.
        sales_staff = invite_member(api_client, headers, org, "po-sales@example.com", "sales_staff")
        sales_create = create_po(api_client, sales_staff, supplier["id"], [po_line(variant_id, "1", "1.0000")])
        assert sales_create.status_code == 403
        sales_receive = receive(api_client, sales_staff, order["id"], warehouse["id"], [rc_line(variant_id, "1")], "ks")
        assert sales_receive.status_code == 403


class TestReferenceIntegrity:
    def test_receipt_movement_reference_integrity(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        """5.5: every receipt movement references a real receipt and vice versa."""
        _, org, th, _, _, variant_id, warehouse, supplier, _ = orders_owner(api_client, "po17")
        order = create_po(api_client, th, supplier["id"], [po_line(variant_id, "10", "2.0000")]).json()
        assert api_client.post(f"{PO}/{order['id']}/submit", headers=th).status_code == 200
        first = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "4")], "k-1")
        assert first.status_code == 201, first.text
        second = receive(api_client, th, order["id"], warehouse["id"], [rc_line(variant_id, "6")], "k-2")
        assert second.status_code == 201, second.text
        orphan_movements = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT count(*) FROM stock_movements m WHERE m.type = 'receipt' AND ("
            " m.reference_type <> 'receipt' OR m.quantity <= 0 OR"
            " NOT EXISTS (SELECT 1 FROM goods_receipts r WHERE r.organization_id = m.organization_id"
            "            AND r.id = m.reference_id))",
        )
        assert orphan_movements == 0
        orphan_receipts = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT count(*) FROM goods_receipts r WHERE NOT EXISTS ("
            " SELECT 1 FROM stock_movements m WHERE m.organization_id = r.organization_id"
            " AND m.type = 'receipt' AND m.reference_id = r.id)",
        )
        assert orphan_receipts == 0
        unmatched_items = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT count(*) FROM goods_receipt_items ri WHERE NOT EXISTS ("
            " SELECT 1 FROM goods_receipts r"
            " JOIN purchase_order_items poi ON poi.id = ri.order_item_id"
            "      AND poi.organization_id = ri.organization_id"
            " JOIN stock_movements m ON m.reference_id = r.id"
            "      AND m.organization_id = r.organization_id"
            "      AND m.variant_id = poi.variant_id AND m.warehouse_id = r.warehouse_id"
            "      AND m.quantity = ri.quantity"
            " WHERE r.id = ri.receipt_id AND r.organization_id = ri.organization_id)",
        )
        assert unmatched_items == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM goods_receipt_items") == 2