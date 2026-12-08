"""Phase 5 audit trail read integration tests (task 5.4 verify).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- every consequential action category from Phases 2-5 appears (stock changes,
  order transitions, member/role changes, invitations)
- filters: actorId / action / entityType / entityId / from / to
- pagination (limit/offset against total)
- permission surface: owner + inventory_manager -> 200; viewer, sales_staff,
  warehouse_staff, purchasing_staff -> 403
- cross-tenant audit rows are invisible
- metadata is sanitized (no password/token/secret/authorization/cookie keys)
"""
import re

from fastapi.testclient import TestClient

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
PO = "/api/v1/purchase-orders"
SO = "/api/v1/sales-orders"
AUDIT = "/api/v1/audit-logs"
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
    headers, org = owner_with_org(client, f"aud-{suffix}@example.com", f"Audit Org {suffix}")
    th = tenant_headers(headers, org)
    category = make_category(client, th, f"Cat {suffix}")
    unit = make_unit(client, th)
    product = make_product(client, th, category["id"], unit["id"], f"Gadget {suffix}", f"AUD-{suffix}")
    variant_id = product["variants"][0]["id"]
    warehouse = make_warehouse(client, th, f"AWH-{suffix}", f"Depot {suffix}")
    supplier = client.post("/api/v1/suppliers", json={"name": f"Supplier {suffix}"}, headers=th)
    assert supplier.status_code == 201, supplier.text
    customer = client.post("/api/v1/customers", json={"name": f"Customer {suffix}"}, headers=th)
    assert customer.status_code == 201, customer.text
    return headers, org, th, variant_id, warehouse, supplier.json(), customer.json()


def adjust(client: TestClient, th: dict, variant_id: str, warehouse_id: str, quantity: str, key: str):
    line = {"variant_id": variant_id, "warehouse_id": warehouse_id, "quantity": quantity}
    payload = {"reason": "opening_balance", "lines": [line]}
    return client.post(ADJUSTMENTS, json=payload, headers={**th, "Idempotency-Key": key})


def po_line(variant_id: str, ordered: str, unit_cost: str) -> dict:
    return {"variant_id": variant_id, "ordered_quantity": ordered, "unit_cost": unit_cost}


def create_po(client: TestClient, th: dict, supplier_id: str, lines: list):
    return client.post(PO, json={"supplier_id": supplier_id, "lines": lines}, headers=th)


def full_activity(client: TestClient, suffix: str):
    """Exercise every consequential action category from Phases 2-5 in one org."""
    headers, org, th, variant_id, warehouse, supplier, customer = orders_owner(client, suffix)
    # stock.adjusted
    seeded = adjust(client, th, variant_id, warehouse["id"], "10", key=f"seed-{suffix}")
    assert seeded.status_code == 201, seeded.text
    # po.created / po.submitted / receipt.posted
    po = create_po(client, th, supplier["id"], [po_line(variant_id, "6", "4.0000")])
    assert po.status_code == 201, po.text
    assert client.post(f"{PO}/{po.json()['id']}/submit", headers=th).status_code == 200
    received = client.post(
        f"{PO}/{po.json()['id']}/receive",
        json={"warehouse_id": warehouse["id"], "lines": [{"variant_id": variant_id, "quantity": "6"}]},
        headers={**th, "Idempotency-Key": f"rc-{suffix}"},
    )
    assert received.status_code == 201, received.text
    # po.cancelled on a second, unreceived order
    po2 = create_po(client, th, supplier["id"], [po_line(variant_id, "1", "4.0000")])
    assert po2.status_code == 201, po2.text
    assert client.post(f"{PO}/{po2.json()['id']}/submit", headers=th).status_code == 200
    assert client.post(f"{PO}/{po2.json()['id']}/cancel", headers=th).status_code == 200
    # so.created / so.confirmed / fulfillment.posted
    so = client.post(
        SO,
        json={"customer_id": customer["id"],
              "lines": [{"variant_id": variant_id, "ordered_quantity": "4", "unit_price": "9.0000"}]},
        headers=th,
    )
    assert so.status_code == 201, so.text
    assert client.post(f"{SO}/{so.json()['id']}/confirm", headers=th).status_code == 200
    fulfilled = client.post(
        f"{SO}/{so.json()['id']}/fulfill",
        json={"warehouse_id": warehouse["id"], "lines": [{"variant_id": variant_id, "quantity": "4"}]},
        headers={**th, "Idempotency-Key": f"ff-{suffix}"},
    )
    assert fulfilled.status_code == 201, fulfilled.text
    # invitation.issued / invitation.accepted / member.role_changed
    invite_member(client, headers, org, f"aud-member-{suffix}@example.com", "viewer")
    members = client.get(f"{ORG}/{org['id']}/members", headers=th).json()["items"]
    member_id = next(m["user_id"] for m in members if m["email"] == f"aud-member-{suffix}@example.com")
    changed = client.patch(
        f"{ORG}/{org['id']}/members/{member_id}", json={"role": "sales_staff"}, headers=th
    )
    assert changed.status_code == 200, changed.text
    return headers, org, th, po.json()["id"], so.json()["id"]


class TestAuditRead:
    def test_consequential_actions_appear(self, api_client: TestClient) -> None:
        _, _, th, po_id, _ = full_activity(api_client, "act1")
        listing = api_client.get(AUDIT, params={"limit": 100}, headers=th)
        assert listing.status_code == 200, listing.text
        body = listing.json()
        expected = {
            "organization.created",
            "stock.adjusted",
            "po.created",
            "po.submitted",
            "po.cancelled",
            "receipt.posted",
            "so.created",
            "so.confirmed",
            "fulfillment.posted",
            "invitation.issued",
            "invitation.accepted",
            "member.role_changed",
        }
        actions = {entry["action"] for entry in body["items"]}
        assert expected <= actions, expected - actions
        po_created = [e for e in body["items"] if e["action"] == "po.created" and e["entity_id"] == po_id]
        assert po_created
        assert po_created[0]["actor_email"] == "aud-act1@example.com"
        assert po_created[0]["entity_type"] == "purchase_order"
        assert isinstance(po_created[0]["metadata"], dict)
        assert po_created[0]["occurred_at"]

    def test_filters_and_pagination(self, api_client: TestClient) -> None:
        _, _, th, po_id, _ = full_activity(api_client, "filt1")
        all_entries = api_client.get(AUDIT, params={"limit": 100}, headers=th).json()
        total = all_entries["total"]
        assert total >= 12
        # action filter
        by_action = api_client.get(AUDIT, params={"action": "po.created", "limit": 100}, headers=th).json()
        assert by_action["total"] >= 1
        assert all(entry["action"] == "po.created" for entry in by_action["items"])
        # entityType + entityId -> exactly that order's audit history
        by_entity = api_client.get(
            AUDIT, params={"entityType": "purchase_order", "entityId": po_id}, headers=th
        ).json()
        assert by_entity["total"] == 2
        assert {entry["action"] for entry in by_entity["items"]} == {"po.created", "po.submitted"}
        # actorId filter
        actor_id = all_entries["items"][0]["actor_id"]
        by_actor = api_client.get(AUDIT, params={"actorId": actor_id, "limit": 100}, headers=th).json()
        assert by_actor["total"] >= 1
        assert all(entry["actor_id"] == actor_id for entry in by_actor["items"])
        # from/to window: nothing existed before 2000; everything from 2000 on
        before = api_client.get(AUDIT, params={"to": "2000-01-01T00:00:00Z"}, headers=th).json()
        assert before["total"] == 0
        after = api_client.get(
            AUDIT, params={"from": "2000-01-01T00:00:00Z", "limit": 100}, headers=th
        ).json()
        assert after["total"] == total
        # pagination
        page = api_client.get(AUDIT, params={"limit": 2}, headers=th).json()
        assert len(page["items"]) == 2 and page["total"] == total
        tail = api_client.get(AUDIT, params={"limit": 2, "offset": total}, headers=th).json()
        assert tail["items"] == []

    def test_permission_surface(self, api_client: TestClient) -> None:
        headers, org = owner_with_org(api_client, "audperm@example.com", "Audit Perm Org")
        th = tenant_headers(headers, org)
        assert api_client.get(AUDIT, headers=th).status_code == 200
        manager = invite_member(api_client, headers, org, "aud-im@example.com", "inventory_manager")
        assert api_client.get(AUDIT, headers=manager).status_code == 200
        for role in ("viewer", "sales_staff", "warehouse_staff", "purchasing_staff"):
            member = invite_member(api_client, headers, org, f"aud-{role}@example.com", role)
            assert api_client.get(AUDIT, headers=member).status_code == 403, role

    def test_cross_tenant_rows_invisible(self, api_client: TestClient) -> None:
        _, _, th_a, variant_a, _, sup_a, _ = orders_owner(api_client, "xta")
        _, _, th_b, variant_b, _, sup_b, _ = orders_owner(api_client, "xtb")
        po_a = create_po(api_client, th_a, sup_a["id"], [po_line(variant_a, "5", "2.0000")]).json()
        po_b = create_po(api_client, th_b, sup_b["id"], [po_line(variant_b, "5", "2.0000")]).json()
        a_view = api_client.get(AUDIT, params={"action": "po.created"}, headers=th_a).json()
        assert a_view["total"] == 1
        assert a_view["items"][0]["entity_id"] == po_a["id"]
        b_view = api_client.get(AUDIT, params={"action": "po.created"}, headers=th_b).json()
        assert b_view["total"] == 1
        assert b_view["items"][0]["entity_id"] == po_b["id"]

    def test_metadata_sanitized(self, api_client: TestClient) -> None:
        _, _, th, _, _ = full_activity(api_client, "san1")
        entries = api_client.get(AUDIT, params={"limit": 100}, headers=th).json()["items"]
        assert entries
        pattern = re.compile(r"(password|token|secret|authorization|cookie)", re.IGNORECASE)
        for entry in entries:
            assert not any(pattern.search(str(key)) for key in entry["metadata"]), entry["action"]