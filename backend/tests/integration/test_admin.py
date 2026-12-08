"""Phase 6.5 platform admin integration tests (tasks 6.5 verify).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- separate explicit authorization: unauthenticated -> 401; tenant-role
  credentials (even an owner) -> 403 on every admin endpoint
- platform admin list: pagination envelope, ?status filter, member_count
- suspend blocks all member access (403 at tenant-context resolution)
  while preserving every row; reactivate restores access per memberships
- already suspended/active -> 409 invalid_state; unknown org -> 404
  organization_not_found
- every action audited under the target organization with the platform
  marker, visible to the organization's owner
- the platform admin obtains no tenant business data through any other
  endpoint (spec §5.13.1(1))
"""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from conftest import TEST_DB_NAME, admin_url

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
ADMIN = "/api/v1/admin/organizations"
PRODUCTS = "/api/v1/products"
AUDIT = "/api/v1/audit-logs"


def register(api_client: TestClient, email: str):
    return api_client.post(f"{AUTH}/register", json={"email": email, "password": "GoodPass1234"})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def owner_with_org(api_client: TestClient, email: str, name: str):
    owner = register(api_client, email)
    headers = auth_headers(owner)
    response = api_client.post(ORG, json={"name": name, "currency": "USD", "timezone": "UTC"}, headers=headers)
    assert response.status_code == 201, response.text
    return headers, response.json()


def tenant_headers(headers: dict, org: dict) -> dict:
    return {**headers, "X-Organization-Id": org["id"]}


def platform_admin_headers(api_client: TestClient, email: str) -> dict:
    """Register, then flip is_platform_admin with admin credentials.

    Test-only provisioning: the API itself never uses admin credentials.
    get_current_user re-reads the flag from the database on every request,
    so the already-issued token picks the promotion up immediately.
    """
    registered = register(api_client, email)
    engine = create_engine(admin_url(TEST_DB_NAME))
    try:
        with engine.connect() as connection:
            connection.execute(
                text("UPDATE users SET is_platform_admin = true WHERE email = :email"),
                {"email": email},
            )
            connection.commit()
    finally:
        engine.dispose()
    return auth_headers(registered)


def admin_org_pages(api_client: TestClient, headers: dict, query: str = "") -> list[dict]:
    """Walk every page of the admin organization list (the shared session DB holds many orgs)."""
    items: list[dict] = []
    offset = 0
    while True:
        response = api_client.get(f"{ADMIN}?limit=100&offset={offset}{query}", headers=headers)
        assert response.status_code == 200, response.text
        page = response.json()
        items.extend(page["items"])
        offset += page["limit"]
        if offset >= page["total"]:
            return items


def make_category(api_client: TestClient, th: dict, name: str) -> dict:
    response = api_client.post("/api/v1/categories", json={"name": name}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_unit(api_client: TestClient, th: dict, code: str) -> dict:
    response = api_client.post("/api/v1/units", json={"code": code, "name": code, "precision": 0}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_product(api_client: TestClient, th: dict, category_id: str, unit_id: str, sku: str) -> dict:
    response = api_client.post(
        PRODUCTS,
        json={
            "category_id": category_id,
            "name": f"Product {sku}",
            "description": None,
            "attributes": {},
            "variants": [{"sku": sku, "unit_id": unit_id, "cost_price": "10.0000", "sale_price": "25.0000"}],
        },
        headers=th,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_admin_endpoints_require_authentication(api_client):
    paths = (
        ("get", ADMIN),
        ("post", f"{ADMIN}/{uuid.uuid4()}/suspend"),
        ("post", f"{ADMIN}/{uuid.uuid4()}/reactivate"),
    )
    for method, path in paths:
        response = getattr(api_client, method)(path)
        assert response.status_code == 401, path
        assert response.json()["error"]["code"] == "unauthenticated"


def test_tenant_roles_always_forbidden(api_client):
    headers, org = owner_with_org(api_client, "admin-forbidden@example.com", "Forbidden Org")
    # even the organization owner is rejected: platform admin is a separate user-scoped flag
    paths = (
        ("get", ADMIN),
        ("post", f"{ADMIN}/{org['id']}/suspend"),
        ("post", f"{ADMIN}/{org['id']}/reactivate"),
    )
    for method, path in paths:
        response = getattr(api_client, method)(path, headers=headers)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "forbidden"
    # an organization context does not help either
    response = api_client.get(ADMIN, headers=tenant_headers(headers, org))
    assert response.status_code == 403


def test_platform_admin_lists_organizations(api_client):
    _, org_a = owner_with_org(api_client, "admin-list-a@example.com", "List Org A")
    headers_b, org_b = owner_with_org(api_client, "admin-list-b@example.com", "List Org B")
    # a second active member in org B -> member_count distinguishes per organization
    invitation = api_client.post(
        f"{ORG}/{org_b['id']}/invitations",
        json={"email": "admin-list-b2@example.com", "role": "viewer"},
        headers=tenant_headers(headers_b, org_b),
    )
    assert invitation.status_code == 201, invitation.text
    accepted = api_client.post(
        "/api/v1/invitations/accept",
        json={"token": invitation.json()["token"]},
        headers=auth_headers(register(api_client, "admin-list-b2@example.com")),
    )
    assert accepted.status_code == 201, accepted.text

    admin = platform_admin_headers(api_client, "admin-lister@example.com")
    items = admin_org_pages(api_client, admin)
    by_id = {item["id"]: item for item in items}
    assert org_a["id"] in by_id
    assert org_b["id"] in by_id
    assert by_id[org_a["id"]]["member_count"] == 1
    assert by_id[org_b["id"]]["member_count"] == 2
    assert by_id[org_a["id"]]["status"] == "active"
    assert set(by_id[org_a["id"]]) == {"id", "name", "slug", "status", "member_count", "created_at"}

    # the pagination envelope is present on a single page too
    page = api_client.get(ADMIN, headers=admin).json()
    assert set(page) == {"items", "total", "limit", "offset"}
    assert page["total"] >= 2


def test_status_filter_and_validation(api_client):
    _, org = owner_with_org(api_client, "admin-filter@example.com", "Filter Org")
    admin = platform_admin_headers(api_client, "admin-filterer@example.com")

    response = api_client.get(f"{ADMIN}?status=bogus", headers=admin)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"

    suspended = api_client.post(f"{ADMIN}/{org['id']}/suspend", headers=admin)
    assert suspended.status_code == 200, suspended.text
    assert suspended.json() == {"status": "suspended"}

    suspended_items = admin_org_pages(api_client, admin, "&status=suspended")
    suspended_ids = {item["id"] for item in suspended_items}
    assert org["id"] in suspended_ids
    assert all(item["status"] == "suspended" for item in suspended_items)

    active_items = admin_org_pages(api_client, admin, "&status=active")
    active_ids = {item["id"] for item in active_items}
    assert org["id"] not in active_ids
    assert all(item["status"] == "active" for item in active_items)


def test_suspend_blocks_members_and_preserves_data(api_client):
    headers, org = owner_with_org(api_client, "admin-suspend@example.com", "Suspend Org")
    th = tenant_headers(headers, org)
    category = make_category(api_client, th, "SuspendCat")
    unit = make_unit(api_client, th, "SUSPEND-PCS")
    product = make_product(api_client, th, category["id"], unit["id"], "SUSPEND-SKU-1")
    assert any(item["id"] == product["id"] for item in api_client.get(PRODUCTS, headers=th).json()["items"])

    admin = platform_admin_headers(api_client, "admin-suspender@example.com")
    suspended = api_client.post(f"{ADMIN}/{org['id']}/suspend", headers=admin)
    assert suspended.status_code == 200, suspended.text
    assert suspended.json() == {"status": "suspended"}

    # every member request on the suspended organization -> 403 at tenant-context resolution
    response = api_client.get(PRODUCTS, headers=th)
    assert response.status_code == 403
    assert response.json()["error"]["message"] == "organization is suspended"

    # every row is preserved (read via admin credentials, test-only)
    engine = create_engine(admin_url(TEST_DB_NAME))
    try:
        with engine.connect() as connection:
            count = connection.execute(
                text("SELECT count(*) FROM products WHERE id = :pid"), {"pid": product["id"]}
            ).scalar_one()
    finally:
        engine.dispose()
    assert count == 1

    # reactivate restores access per memberships, with the data intact
    reactivated = api_client.post(f"{ADMIN}/{org['id']}/reactivate", headers=admin)
    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json() == {"status": "active"}
    response = api_client.get(PRODUCTS, headers=th)
    assert response.status_code == 200, response.text
    assert any(item["id"] == product["id"] for item in response.json()["items"])


def test_status_transitions_conflict_and_not_found(api_client):
    _, org = owner_with_org(api_client, "admin-conflict@example.com", "Conflict Org")
    admin = platform_admin_headers(api_client, "admin-conflicter@example.com")

    unknown = api_client.post(f"{ADMIN}/{uuid.uuid4()}/suspend", headers=admin)
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "organization_not_found"

    suspended = api_client.post(f"{ADMIN}/{org['id']}/suspend", headers=admin)
    assert suspended.status_code == 200, suspended.text
    again = api_client.post(f"{ADMIN}/{org['id']}/suspend", headers=admin)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "invalid_state"

    reactivated = api_client.post(f"{ADMIN}/{org['id']}/reactivate", headers=admin)
    assert reactivated.status_code == 200, reactivated.text
    again = api_client.post(f"{ADMIN}/{org['id']}/reactivate", headers=admin)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "invalid_state"


def test_status_change_audited_with_platform_marker(api_client):
    headers, org = owner_with_org(api_client, "admin-audit@example.com", "Audit Org")
    admin = platform_admin_headers(api_client, "admin-auditor@example.com")

    suspended = api_client.post(f"{ADMIN}/{org['id']}/suspend", headers=admin)
    assert suspended.status_code == 200, suspended.text

    # while suspended, even the owner cannot read the audit trail (all member access blocked)
    blocked = api_client.get(f"{AUDIT}?action=org.status_changed", headers=tenant_headers(headers, org))
    assert blocked.status_code == 403
    assert blocked.json()["error"]["message"] == "organization is suspended"

    reactivated = api_client.post(f"{ADMIN}/{org['id']}/reactivate", headers=admin)
    assert reactivated.status_code == 200, reactivated.text

    # after reactivation the owner sees both platform actions under the organization
    response = api_client.get(
        f"{AUDIT}?action=org.status_changed&limit=10", headers=tenant_headers(headers, org)
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 2
    by_transition = {(item["metadata"]["from"], item["metadata"]["to"]): item for item in items}
    suspend_entry = by_transition[("active", "suspended")]
    reactivate_entry = by_transition[("suspended", "active")]
    for entry in (suspend_entry, reactivate_entry):
        assert entry["entity_type"] == "organization"
        assert entry["entity_id"] == org["id"]
        assert entry["metadata"]["platform"] is True
        # the actor is the platform admin, who is not a member of the organization
        assert entry["actor_email"] is None


def test_platform_admin_obtains_no_tenant_data(api_client):
    headers, org = owner_with_org(api_client, "admin-isolate@example.com", "Isolated Org")
    th = tenant_headers(headers, org)
    category = make_category(api_client, th, "IsolateCat")
    unit = make_unit(api_client, th, "ISOLATE-PCS")
    make_product(api_client, th, category["id"], unit["id"], "ISOLATE-SKU-1")

    admin = platform_admin_headers(api_client, "admin-isolator@example.com")
    # not a member: tenant-context resolution denies every business endpoint
    for path in (PRODUCTS, "/api/v1/categories", "/api/v1/units", AUDIT):
        response = api_client.get(path, headers=tenant_headers(admin, org))
        assert response.status_code == 403, path
    # non-member organization detail is indistinguishable from missing (no data either way)
    response = api_client.get(f"{ORG}/{org['id']}", headers=admin)
    assert response.status_code == 404
    # the membership list shows only joined organizations
    response = api_client.get(ORG, headers=admin)
    assert response.status_code == 200
    assert all(item["id"] != org["id"] for item in response.json())