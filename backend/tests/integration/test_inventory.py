"""Phase 4 inventory integration tests (tasks 4.2/4.3 verify).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- adjustments: first operation upserts the balance row, exact decimal readback
- idempotency: same key + same fingerprint replays the stored response with
  no double application; same key + different fingerprint -> 409
- insufficient stock: 409 with available quantity, nothing recorded
  (no movement, no balance change, no transfer row)
- transfers: conservation (source decrement = destination increment),
  two movements per line, same-warehouse -> 422
- validation: reason required, non-zero quantity, scale cap, archived
  warehouse -> 422 warehouse_inactive, cross-tenant refs -> 404,
  missing Idempotency-Key -> 422
- permission surface: viewer -> 403, warehouse_staff -> allowed
"""
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
ADJUSTMENTS = "/api/v1/inventory/adjustments"
TRANSFERS = "/api/v1/inventory/transfers"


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
        f"{ORG}/{org['id']}/invitations", json={"email": email, "role": role}, headers=tenant_headers(owner_headers, org)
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


def stock_owner(client: TestClient, suffix: str):
    """Owner + org + one variant + two active warehouses, ready for stock ops."""
    headers, org = owner_with_org(client, f"inv-{suffix}@example.com", f"Inv Org {suffix}")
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
    reason: str = "opening_balance",
    reference: str | None = None,
):
    payload = {"reason": reason, "lines": [{"variant_id": variant_id, "warehouse_id": warehouse_id, "quantity": quantity}]}
    if reference is not None:
        payload["reference"] = reference
    return client.post(ADJUSTMENTS, json=payload, headers={**th, "Idempotency-Key": key})


def transfer(client: TestClient, th: dict, source: str, destination: str, variant_id: str, quantity: str, key: str):
    payload = {
        "source_warehouse_id": source,
        "destination_warehouse_id": destination,
        "lines": [{"variant_id": variant_id, "quantity": quantity}],
    }
    return client.post(TRANSFERS, json=payload, headers={**th, "Idempotency-Key": key})


def db_scalar(conn: Connection, org_id: str, sql: str) -> int:
    """Count/inspect tenant tables as the runtime role under an explicit context."""
    conn.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_id})
    return conn.execute(text(sql)).scalar_one()


class TestAdjustments:
    def test_first_operation_upserts_balance_row(self, api_client: TestClient, test_db_connection: Connection) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "adj1")
        response = adjust(api_client, th, variant_id, wh1["id"], "10", key="k-adj1")
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "completed"
        assert body["lines"][0]["on_hand"] == "10.000000"
        assert body["lines"][0]["movement_id"]
        # The balance row was lazily upserted with the exact quantity.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM inventory_levels") == 1
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "10.000000"

    def test_signed_lines_and_exact_readback(self, api_client: TestClient) -> None:
        _, _, th, variant_id, wh1, _ = stock_owner(api_client, "adj2")
        assert adjust(api_client, th, variant_id, wh1["id"], "0.5", key="k1").status_code == 201
        response = adjust(api_client, th, variant_id, wh1["id"], "-0.25", key="k2", reason="correction")
        assert response.status_code == 201, response.text
        assert response.json()["lines"][0]["on_hand"] == "0.250000"

    def test_reason_required_and_quantity_validation(self, api_client: TestClient) -> None:
        _, _, th, variant_id, wh1, _ = stock_owner(api_client, "adj3")
        base = {"lines": [{"variant_id": variant_id, "warehouse_id": wh1["id"], "quantity": "5"}]}
        # Missing reason -> 422.
        missing = api_client.post(ADJUSTMENTS, json=base, headers={**th, "Idempotency-Key": "k1"})
        assert missing.status_code == 422
        # Zero quantity -> 422.
        zero = adjust(api_client, th, variant_id, wh1["id"], "0", key="k2")
        assert zero.status_code == 422
        # More than 6 decimal places -> 422 (matches NUMERIC(18,6) exactly).
        deep = adjust(api_client, th, variant_id, wh1["id"], "1.1234567", key="k3")
        assert deep.status_code == 422
        # Empty lines -> 422.
        empty = api_client.post(ADJUSTMENTS, json={"reason": "r", "lines": []}, headers={**th, "Idempotency-Key": "k4"})
        assert empty.status_code == 422
        # Missing Idempotency-Key -> 422.
        no_key = api_client.post(
            ADJUSTMENTS, json={"reason": "r", "lines": base["lines"]}, headers=th
        )
        assert no_key.status_code == 422

    def test_archived_warehouse_rejected(self, api_client: TestClient) -> None:
        _, _, th, variant_id, _wh1, _ = stock_owner(api_client, "adj4")
        archived_wh = make_warehouse(api_client, th, "WH-OLD", "Old depot")
        assert api_client.post(f"/api/v1/warehouses/{archived_wh['id']}/archive", headers=th).status_code == 204
        response = adjust(api_client, th, variant_id, archived_wh["id"], "5", key="k1")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "warehouse_inactive"

    def test_cross_tenant_references_404(self, api_client: TestClient) -> None:
        _, _, _th_a, variant_a, wh_a, _ = stock_owner(api_client, "adj5a")
        _, _, th_b, variant_b, wh_b, _ = stock_owner(api_client, "adj5b")
        # B referencing A's variant -> 404 (RLS hides it; existence never revealed).
        stolen_variant = adjust(api_client, th_b, variant_a, wh_b["id"], "5", key="k1")
        assert stolen_variant.status_code == 404
        stolen_warehouse = adjust(api_client, th_b, variant_b, wh_a["id"], "5", key="k2")
        assert stolen_warehouse.status_code == 404


class TestIdempotency:
    def test_replay_returns_stored_response_without_double_application(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "idem1")
        first = adjust(api_client, th, variant_id, wh1["id"], "7", key="k-replay")
        assert first.status_code == 201, first.text
        second = adjust(api_client, th, variant_id, wh1["id"], "7", key="k-replay")
        assert second.status_code == 200
        assert second.json() == first.json()
        # Applied exactly once: one movement, balance still 7.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 1
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "7.000000"

    def test_same_key_different_fingerprint_conflict(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "idem2")
        assert adjust(api_client, th, variant_id, wh1["id"], "7", key="k-conflict").status_code == 201
        conflict = adjust(api_client, th, variant_id, wh1["id"], "9", key="k-conflict")
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "idempotency_key_conflict"
        # Nothing changed.
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "7.000000"

    def test_scopes_are_independent(self, api_client: TestClient) -> None:
        """The same key under a different scope (transfer) is a distinct claim."""
        _, _, th, variant_id, wh1, wh2 = stock_owner(api_client, "idem3")
        assert adjust(api_client, th, variant_id, wh1["id"], "10", key="shared").status_code == 201
        response = transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "4", key="shared")
        assert response.status_code == 201, response.text


class TestInsufficientStock:
    def test_adjustment_below_zero_rejected_nothing_recorded(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, _ = stock_owner(api_client, "ins1")
        assert adjust(api_client, th, variant_id, wh1["id"], "5", key="k1").status_code == 201
        rejected = adjust(api_client, th, variant_id, wh1["id"], "-6", key="k2", reason="correction")
        assert rejected.status_code == 409
        error = rejected.json()["error"]
        assert error["code"] == "insufficient_stock"
        assert error["details"][0]["available"] == "5.000000"
        # No extra movement, no idempotency claim for the rejected key, balance intact.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 1
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_adjustments") == 1
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "5.000000"

    def test_insufficient_transfer_rejects_whole_operation(
        self, api_client: TestClient, test_db_connection: Connection
    ) -> None:
        _, org, th, variant_id, wh1, wh2 = stock_owner(api_client, "ins2")
        assert adjust(api_client, th, variant_id, wh1["id"], "5", key="k1").status_code == 201
        rejected = transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "8", key="k2")
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "insufficient_stock"
        # Nothing changed: no transfer row, no extra movements, no destination balance.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_transfers") == 0
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 1
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM inventory_levels") == 1
        on_hand = db_scalar(test_db_connection, org["id"], "SELECT on_hand FROM inventory_levels")
        assert str(on_hand) == "5.000000"


class TestTransfers:
    def test_conservation_and_movement_pair(self, api_client: TestClient, test_db_connection: Connection) -> None:
        _, org, th, variant_id, wh1, wh2 = stock_owner(api_client, "tr1")
        assert adjust(api_client, th, variant_id, wh1["id"], "10", key="k1").status_code == 201
        response = transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "4", key="k2")
        assert response.status_code == 201, response.text
        line = response.json()["lines"][0]
        assert line["source_on_hand"] == "6.000000"
        assert line["destination_on_hand"] == "4.000000"
        assert line["out_movement_id"] != line["in_movement_id"]
        # One adjustment movement + exactly two transfer movements.
        assert db_scalar(test_db_connection, org["id"], "SELECT count(*) FROM stock_movements") == 3
        types = db_scalar(
            test_db_connection,
            org["id"],
            "SELECT count(*) FROM stock_movements WHERE type IN ('transfer_out', 'transfer_in')",
        )
        assert types == 2

    def test_same_warehouse_rejected(self, api_client: TestClient) -> None:
        _, _, th, variant_id, wh1, _ = stock_owner(api_client, "tr2")
        response = transfer(api_client, th, wh1["id"], wh1["id"], variant_id, "4", key="k1")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "same_warehouse"

    def test_archived_warehouse_rejected(self, api_client: TestClient) -> None:
        _, _, th, variant_id, wh1, wh2 = stock_owner(api_client, "tr3")
        assert api_client.post(f"/api/v1/warehouses/{wh2['id']}/archive", headers=th).status_code == 204
        assert adjust(api_client, th, variant_id, wh1["id"], "10", key="k1").status_code == 201
        response = transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "4", key="k2")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "warehouse_inactive"


class TestPermissions:
    def test_viewer_forbidden_warehouse_staff_allowed(self, api_client: TestClient) -> None:
        owner_headers, org, _th, variant_id, wh1, _ = stock_owner(api_client, "perm1")
        viewer = invite_member(api_client, owner_headers, org, "inv-perm1-viewer@example.com", "viewer")
        denied = adjust(api_client, viewer, variant_id, wh1["id"], "5", key="k1")
        assert denied.status_code == 403
        denied_transfer = transfer(api_client, viewer, wh1["id"], wh1["id"], variant_id, "1", key="k2")
        assert denied_transfer.status_code == 403

        staff = invite_member(api_client, owner_headers, org, "inv-perm1-staff@example.com", "warehouse_staff")
        allowed = adjust(api_client, staff, variant_id, wh1["id"], "5", key="k3")
        assert allowed.status_code == 201, allowed.text

LEVELS = "/api/v1/inventory/levels"
MOVEMENTS = "/api/v1/inventory/movements"
RULES = "/api/v1/reorder-rules"


class TestLevels:
    def test_levels_view_filters_and_low_stock(self, api_client: TestClient) -> None:
        _, _, th, variant_id, wh1, wh2 = stock_owner(api_client, "lvl1")
        assert adjust(api_client, th, variant_id, wh1["id"], "10", key="k1").status_code == 201
        assert transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "4", key="k2").status_code == 201

        levels = api_client.get(LEVELS, headers=th)
        assert levels.status_code == 200, levels.text
        assert levels.json()["total"] == 2
        by_wh = {item["warehouse_id"]: item for item in levels.json()["items"]}
        assert by_wh[wh1["id"]]["on_hand"] == "6.000000"
        assert by_wh[wh2["id"]]["on_hand"] == "4.000000"
        first = levels.json()["items"][0]
        assert first["sku"] == "SKU-lvl1"
        assert first["product_name"] == "Widget lvl1"
        assert first["unit_code"] == "pcs"
        assert first["warehouse_code"]
        assert first["reorder_rule"] is None

        only_wh2 = api_client.get(LEVELS, params={"warehouseId": wh2["id"]}, headers=th)
        assert only_wh2.json()["total"] == 1
        assert only_wh2.json()["items"][0]["warehouse_id"] == wh2["id"]

        by_product = api_client.get(LEVELS, params={"productId": first["product_id"]}, headers=th)
        assert by_product.json()["total"] == 2
        by_variant = api_client.get(LEVELS, params={"variantId": variant_id}, headers=th)
        assert by_variant.json()["total"] == 2

        # Low stock requires a rule (D5): drain wh2 to 0, still not low without a rule.
        assert adjust(api_client, th, variant_id, wh2["id"], "-4", key="k3", reason="correction").status_code == 201
        low = api_client.get(LEVELS, params={"lowStock": "true"}, headers=th)
        assert low.json()["total"] == 0

        # Boundary: on_hand == threshold counts as low stock (spec §5.7.1(10)).
        rule = api_client.post(
            RULES,
            json={"variant_id": variant_id, "warehouse_id": wh1["id"], "threshold": "6", "reorder_quantity": "20"},
            headers=th,
        )
        assert rule.status_code == 201, rule.text
        low = api_client.get(LEVELS, params={"lowStock": "true"}, headers=th)
        assert low.json()["total"] == 1
        item = low.json()["items"][0]
        assert item["warehouse_id"] == wh1["id"]
        assert item["reorder_rule"]["id"] == rule.json()["id"]
        assert item["reorder_rule"]["threshold"] == "6.000000"

    def test_levels_cross_tenant_empty(self, api_client: TestClient) -> None:
        _, _, th_a, variant_a, wh_a, _ = stock_owner(api_client, "lvl2a")
        assert adjust(api_client, th_a, variant_a, wh_a["id"], "3", key="k1").status_code == 201
        _, _, th_b, _, _, _ = stock_owner(api_client, "lvl2b")
        levels_b = api_client.get(LEVELS, headers=th_b)
        assert levels_b.status_code == 200
        assert levels_b.json()["total"] == 0


class TestMovements:
    def test_history_types_references_ordering(self, api_client: TestClient) -> None:
        _, _, th, variant_id, wh1, wh2 = stock_owner(api_client, "mv1")
        opening = adjust(api_client, th, variant_id, wh1["id"], "10", key="k1")
        moved = transfer(api_client, th, wh1["id"], wh2["id"], variant_id, "4", key="k2")
        correction = adjust(api_client, th, variant_id, wh2["id"], "-1", key="k3", reason="correction")
        assert opening.status_code == moved.status_code == correction.status_code == 201

        history = api_client.get(MOVEMENTS, headers=th)
        assert history.status_code == 200, history.text
        items = history.json()["items"]
        assert history.json()["total"] == 4
        # Ordered by occurrence; exactly as recorded. The transfer's out/in
        # pair shares one transaction timestamp, so only its pair order is
        # arbitrary (stable id tiebreak); across operations the order is exact.
        assert items[0]["type"] == "adjustment"
        assert items[0]["quantity"] == "10.000000"
        assert items[0]["reference_type"] == "adjustment"
        assert items[0]["reference_id"] == opening.json()["id"]
        assert sorted(item["type"] for item in items[1:3]) == ["transfer_in", "transfer_out"]
        assert sorted(item["quantity"] for item in items[1:3]) == ["-4.000000", "4.000000"]
        assert all(item["reference_type"] == "transfer" for item in items[1:3])
        assert all(item["reference_id"] == moved.json()["id"] for item in items[1:3])
        assert items[3]["type"] == "adjustment"
        assert items[3]["quantity"] == "-1.000000"
        assert items[3]["reference_id"] == correction.json()["id"]
        assert all(item["sku"] == "SKU-mv1" for item in items)
        actors = {item["actor_id"] for item in items}
        assert len(actors) == 1 and actors != {None}

        # Filters.
        by_type = api_client.get(MOVEMENTS, params={"type": "adjustment"}, headers=th)
        assert by_type.json()["total"] == 2
        by_reference = api_client.get(MOVEMENTS, params={"referenceType": "transfer"}, headers=th)
        assert by_reference.json()["total"] == 2
        by_reference_id = api_client.get(MOVEMENTS, params={"referenceId": moved.json()["id"]}, headers=th)
        assert by_reference_id.json()["total"] == 2
        by_warehouse = api_client.get(MOVEMENTS, params={"warehouseId": wh2["id"]}, headers=th)
        assert by_warehouse.json()["total"] == 2
        bad_type = api_client.get(MOVEMENTS, params={"type": "teleport"}, headers=th)
        assert bad_type.status_code == 422

        # Time window: inclusive boundaries on occurred_at.
        first_at = items[0]["occurred_at"]
        from_only = api_client.get(MOVEMENTS, params={"from": first_at}, headers=th)
        assert from_only.json()["total"] == 4
        to_first = api_client.get(MOVEMENTS, params={"to": first_at}, headers=th)
        assert to_first.json()["total"] == 1


class TestReorderRules:
    def test_crud_uniqueness_and_validation(self, api_client: TestClient) -> None:
        _, _, th, variant_id, wh1, _ = stock_owner(api_client, "rule1")
        created = api_client.post(
            RULES,
            json={"variant_id": variant_id, "warehouse_id": wh1["id"], "threshold": "5", "reorder_quantity": "20"},
            headers=th,
        )
        assert created.status_code == 201, created.text
        rule = created.json()
        assert rule["threshold"] == "5.000000"
        assert rule["reorder_quantity"] == "20.000000"

        duplicate = api_client.post(
            RULES,
            json={"variant_id": variant_id, "warehouse_id": wh1["id"], "threshold": "1", "reorder_quantity": "2"},
            headers=th,
        )
        assert duplicate.status_code == 409

        # Validation: negative threshold, zero reorder quantity, deep scale.
        bad_threshold = api_client.post(
            RULES, json={"variant_id": variant_id, "warehouse_id": wh1["id"], "threshold": "-1",
                         "reorder_quantity": "2"}, headers=th)
        assert bad_threshold.status_code == 422
        bad_quantity = api_client.post(
            RULES, json={"variant_id": variant_id, "warehouse_id": wh1["id"], "threshold": "1",
                         "reorder_quantity": "0"}, headers=th)
        assert bad_quantity.status_code == 422
        deep = api_client.patch(f"{RULES}/{rule['id']}", json={"threshold": "1.1234567"}, headers=th)
        assert deep.status_code == 422

        patched = api_client.patch(f"{RULES}/{rule['id']}", json={"threshold": "3"}, headers=th)
        assert patched.status_code == 200
        assert patched.json()["threshold"] == "3.000000"
        assert patched.json()["reorder_quantity"] == "20.000000"
        untouched = api_client.patch(f"{RULES}/{rule['id']}", json={}, headers=th)
        assert untouched.status_code == 200
        assert untouched.json()["threshold"] == "3.000000"

        listing = api_client.get(RULES, headers=th)
        assert listing.json()["total"] == 1
        filtered = api_client.get(RULES, params={"variantId": variant_id}, headers=th)
        assert filtered.json()["total"] == 1
        other_variant = api_client.get(RULES, params={"variantId": "00000000-0000-0000-0000-000000000000"}, headers=th)
        assert other_variant.json()["total"] == 0

        deleted = api_client.delete(f"{RULES}/{rule['id']}", headers=th)
        assert deleted.status_code == 204
        assert api_client.get(RULES, headers=th).json()["total"] == 0
        assert api_client.patch(f"{RULES}/{rule['id']}", json={"threshold": "1"}, headers=th).status_code == 404
        assert api_client.delete(f"{RULES}/{rule['id']}", headers=th).status_code == 404

    def test_cross_tenant_and_permissions(self, api_client: TestClient) -> None:
        owner_headers, org, _th, variant_id, wh1, _ = stock_owner(api_client, "rule2")
        payload = {"variant_id": variant_id, "warehouse_id": wh1["id"], "threshold": "5", "reorder_quantity": "20"}
        _, _, th_b, _variant_b, wh_b, _ = stock_owner(api_client, "rule2b")
        stolen = api_client.post(RULES, json={**payload, "warehouse_id": wh_b["id"]}, headers=th_b)
        assert stolen.status_code == 404  # cross-tenant variant is invisible

        viewer = invite_member(api_client, owner_headers, org, "inv-rule2-viewer@example.com", "viewer")
        assert api_client.get(RULES, headers=viewer).status_code == 200
        assert api_client.get(LEVELS, headers=viewer).status_code == 200
        assert api_client.get(MOVEMENTS, headers=viewer).status_code == 200
        assert api_client.post(RULES, json=payload, headers=viewer).status_code == 403

        staff = invite_member(api_client, owner_headers, org, "inv-rule2-staff@example.com", "warehouse_staff")
        assert api_client.post(RULES, json=payload, headers=staff).status_code == 201