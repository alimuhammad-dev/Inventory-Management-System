"""Systematic role x operation permission matrix (task 7.1, AGENTS.md section 11).

One organization holds one member per role. Every operation class is exercised
as every role and must match ROLE_PERMISSIONS (core/permissions.py, design
section 2.1.2) exactly:

    operation class           owner  inv_mgr  wh_staff  po_staff  so_staff  viewer
    catalog.write              201     201      403        403       403       403
    warehouses.write           201     201      403        403       403       403
    suppliers.write            201     201      403        201       403       403
    customers.write            201     201      403        403       201       403
    stock.adjust               201     201      201        403       403       403
    stock.transfer             201     201      201        403       403       403
    po.write                   201     201      403        201       403       403
    receive.post               201     201      201        201       403       403
    so.write                   201     201      403        403       201       403
    fulfill.post               201     201      201        403       201       403
    imports.run                201     201      403        403       403       403
    audit.read                 200     200      403        403       403       403
    team.write                 201     403      403        403       403       403
    org.profile.write          200     403      403        403       403       403
    READ (all list endpoints)  200     200      200        200       200       200

403s are enforced server-side by require_permission, which FastAPI solves
before body validation, so a denied role never reaches payload handling.
No request schema accepts organization_id or role (mass-assignment audit:
role only in team endpoints UpdateMemberRequest/InvitationCreateRequest,
which is by design and pattern-validated).
"""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

AUTH = "/api/v1/auth"
ORGS = "/api/v1/organizations"
ACCEPT = "/api/v1/invitations/accept"

ROLES = [
    "owner",
    "inventory_manager",
    "warehouse_staff",
    "purchasing_staff",
    "sales_staff",
    "viewer",
]

READ_PATHS = [
    "/api/v1/categories",
    "/api/v1/products",
    "/api/v1/warehouses",
    "/api/v1/suppliers",
    "/api/v1/customers",
    "/api/v1/purchase-orders",
    "/api/v1/sales-orders",
    "/api/v1/inventory/levels",
    "/api/v1/inventory/movements",
    "/api/v1/dashboard/summary",
]


def register(client: TestClient, email: str):
    return client.post(f"{AUTH}/register", json={"email": email, "password": "GoodPass1234"})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def tenant(headers: dict, org_id: str) -> dict:
    return {**headers, "X-Organization-Id": org_id}


def idem(prefix: str) -> dict:
    return {"Idempotency-Key": f"{prefix}-{uuid.uuid4()}"}


def expect(allowed: list, success: int = 201) -> dict:
    """Full 6-role expectation map: allowed roles get `success`, the rest 403."""
    return {role: (success if role in allowed else 403) for role in ROLES}


def check(world: dict, expected: dict, send) -> None:
    """send(role, headers) -> Response; expected maps every role -> exact status."""
    for role, want in expected.items():
        response = send(role, world["roles"][role])
        assert response.status_code == want, (
            f"{role}: got {response.status_code}, want {want} -- {response.text[:300]}"
        )


@pytest.fixture(scope="module")
def world(test_db_engine: Engine) -> dict:
    """One org, one member per role, prerequisite data, per-role orders.

    Built once per module against the shared disposable test database
    (data persists for the whole session, so unique emails/SKUs are used).
    """
    from inventory_os.database import reset_engine
    from inventory_os.main import app
    from inventory_os.modules.auth import service as auth_service
    from inventory_os.modules.organizations import service as organizations_service

    reset_engine()
    auth_service.login_limiter.reset()
    auth_service.register_limiter.reset()
    organizations_service.invite_limiter.reset()
    with TestClient(app) as client:
        owner = register(client, "pmx-owner@example.com")
        assert owner.status_code == 201, owner.text
        owner_auth = auth_headers(owner)
        created = client.post(
            ORGS,
            json={"name": "Permission Matrix Org", "currency": "USD", "timezone": "UTC"},
            headers=owner_auth,
        )
        assert created.status_code == 201, created.text
        org_id = created.json()["id"]
        owner_th = tenant(owner_auth, org_id)

        roles = {"owner": owner_th}
        member_emails = {
            "inventory_manager": "pmx-im@example.com",
            "warehouse_staff": "pmx-wh@example.com",
            "purchasing_staff": "pmx-po@example.com",
            "sales_staff": "pmx-so@example.com",
            "viewer": "pmx-viewer@example.com",
        }
        for role, email in member_emails.items():
            invitation = client.post(
                f"{ORGS}/{org_id}/invitations",
                json={"email": email, "role": role},
                headers=owner_th,
            )
            assert invitation.status_code == 201, invitation.text
            member = register(client, email)
            assert member.status_code == 201, member.text
            accepted = client.post(
                ACCEPT,
                json={"token": invitation.json()["token"]},
                headers=auth_headers(member),
            )
            assert accepted.status_code == 201, accepted.text
            roles[role] = tenant(auth_headers(member), org_id)

        category = client.post("/api/v1/categories", json={"name": "PMX Root"}, headers=owner_th)
        assert category.status_code == 201, category.text
        unit = client.post(
            "/api/v1/units",
            json={"code": "pcs", "name": "Pieces", "precision": 0},
            headers=owner_th,
        )
        assert unit.status_code == 201, unit.text
        product = client.post(
            "/api/v1/products",
            json={
                "category_id": category.json()["id"],
                "name": "Matrix Widget",
                "attributes": {},
                "variants": [
                    {"sku": "PMX-1", "unit_id": unit.json()["id"], "cost_price": "1", "sale_price": "2"}
                ],
            },
            headers=owner_th,
        )
        assert product.status_code == 201, product.text
        variant_id = product.json()["variants"][0]["id"]
        wh1 = client.post("/api/v1/warehouses", json={"code": "PMX-W1", "name": "Main"}, headers=owner_th)
        wh2 = client.post("/api/v1/warehouses", json={"code": "PMX-W2", "name": "Depot"}, headers=owner_th)
        assert wh1.status_code == 201, wh1.text
        assert wh2.status_code == 201, wh2.text
        wh1_id, wh2_id = wh1.json()["id"], wh2.json()["id"]
        supplier = client.post("/api/v1/suppliers", json={"name": "PMX Supplier"}, headers=owner_th)
        customer = client.post("/api/v1/customers", json={"name": "PMX Customer"}, headers=owner_th)
        assert supplier.status_code == 201, supplier.text
        assert customer.status_code == 201, customer.text

        # Opening stock in wh1 (adjustments are delta-based movements).
        opened = client.post(
            "/api/v1/inventory/adjustments",
            json={
                "reason": "opening_balance",
                "lines": [{"variant_id": variant_id, "warehouse_id": wh1_id, "quantity": "1000"}],
            },
            headers={**owner_th, **idem("pmx-open")},
        )
        assert opened.status_code == 201, opened.text

        # One submitted PO per receive-permitted role (receive needs submitted).
        po_ids = {}
        for role in ["owner", "inventory_manager", "warehouse_staff", "purchasing_staff"]:
            po = client.post(
                "/api/v1/purchase-orders",
                json={
                    "supplier_id": supplier.json()["id"],
                    "lines": [{"variant_id": variant_id, "ordered_quantity": "5", "unit_cost": "1"}],
                },
                headers=owner_th,
            )
            assert po.status_code == 201, po.text
            submitted = client.post(
                f"/api/v1/purchase-orders/{po.json()['id']}/submit", headers=owner_th
            )
            assert submitted.status_code == 200, submitted.text
            po_ids[role] = po.json()["id"]

        # One confirmed SO per fulfill-permitted role (fulfill needs confirmed).
        so_ids = {}
        for role in ["owner", "inventory_manager", "warehouse_staff", "sales_staff"]:
            so = client.post(
                "/api/v1/sales-orders",
                json={
                    "customer_id": customer.json()["id"],
                    "lines": [
                        {"variant_id": variant_id, "ordered_quantity": "1", "unit_price": "2"}
                    ],
                },
                headers=owner_th,
            )
            assert so.status_code == 201, so.text
            confirmed = client.post(f"/api/v1/sales-orders/{so.json()['id']}/confirm", headers=owner_th)
            assert confirmed.status_code == 200, confirmed.text
            so_ids[role] = so.json()["id"]

        yield {
            "org_id": org_id,
            "roles": roles,
            "variant_id": variant_id,
            "wh1_id": wh1_id,
            "wh2_id": wh2_id,
            "supplier_id": supplier.json()["id"],
            "customer_id": customer.json()["id"],
            "po_ids": po_ids,
            "so_ids": so_ids,
        }


class TestPermissionMatrix:
    def test_read_endpoints_available_to_every_role(
        self, api_client: TestClient, world: dict
    ) -> None:
        for path in READ_PATHS:
            for role in ROLES:
                response = api_client.get(path, headers=world["roles"][role])
                assert response.status_code == 200, (
                    f"{role} GET {path}: {response.status_code} -- {response.text[:300]}"
                )

    def test_members_read_available_to_every_role(
        self, api_client: TestClient, world: dict
    ) -> None:
        path = f"{ORGS}/{world['org_id']}/members"
        for role in ROLES:
            response = api_client.get(path, headers=world["roles"][role])
            assert response.status_code == 200, (
                f"{role}: {response.status_code} -- {response.text[:300]}"
            )

    def test_catalog_write(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            name = f"PMX Cat {uuid.uuid4().hex[:8]}"
            return api_client.post("/api/v1/categories", json={"name": name}, headers=headers)

        check(world, expect(["owner", "inventory_manager"]), send)

    def test_warehouses_write(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            code = f"PMX-W-{uuid.uuid4().hex[:8]}"
            return api_client.post(
                "/api/v1/warehouses", json={"code": code, "name": "Extra"}, headers=headers
            )

        check(world, expect(["owner", "inventory_manager"]), send)

    def test_suppliers_write(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            name = f"PMX Supplier {uuid.uuid4().hex[:8]}"
            return api_client.post("/api/v1/suppliers", json={"name": name}, headers=headers)

        check(world, expect(["owner", "inventory_manager", "purchasing_staff"]), send)

    def test_customers_write(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            name = f"PMX Customer {uuid.uuid4().hex[:8]}"
            return api_client.post("/api/v1/customers", json={"name": name}, headers=headers)

        check(world, expect(["owner", "inventory_manager", "sales_staff"]), send)

    def test_stock_adjust(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            payload = {
                "reason": "cycle_count",
                "lines": [
                    {"variant_id": world["variant_id"], "warehouse_id": world["wh1_id"], "quantity": "1"}
                ],
            }
            return api_client.post(
                "/api/v1/inventory/adjustments", json=payload, headers={**headers, **idem("pmx-adj")}
            )

        check(world, expect(["owner", "inventory_manager", "warehouse_staff"]), send)

    def test_stock_transfer(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            payload = {
                "source_warehouse_id": world["wh1_id"],
                "destination_warehouse_id": world["wh2_id"],
                "lines": [{"variant_id": world["variant_id"], "quantity": "1"}],
            }
            return api_client.post(
                "/api/v1/inventory/transfers", json=payload, headers={**headers, **idem("pmx-tr")}
            )

        check(world, expect(["owner", "inventory_manager", "warehouse_staff"]), send)

    def test_po_write(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            payload = {
                "supplier_id": world["supplier_id"],
                "lines": [
                    {"variant_id": world["variant_id"], "ordered_quantity": "1", "unit_cost": "1"}
                ],
            }
            return api_client.post("/api/v1/purchase-orders", json=payload, headers=headers)

        check(world, expect(["owner", "inventory_manager", "purchasing_staff"]), send)

    def test_receive_post(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            order_id = world["po_ids"].get(role, str(uuid.uuid4()))
            payload = {
                "warehouse_id": world["wh1_id"],
                "lines": [{"variant_id": world["variant_id"], "quantity": "5"}],
            }
            return api_client.post(
                f"/api/v1/purchase-orders/{order_id}/receive",
                json=payload,
                headers={**headers, **idem("pmx-recv")},
            )

        check(
            world,
            expect(["owner", "inventory_manager", "warehouse_staff", "purchasing_staff"]),
            send,
        )

    def test_so_write(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            payload = {
                "customer_id": world["customer_id"],
                "lines": [
                    {"variant_id": world["variant_id"], "ordered_quantity": "1", "unit_price": "2"}
                ],
            }
            return api_client.post("/api/v1/sales-orders", json=payload, headers=headers)

        check(world, expect(["owner", "inventory_manager", "sales_staff"]), send)

    def test_fulfill_post(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            order_id = world["so_ids"].get(role, str(uuid.uuid4()))
            payload = {
                "warehouse_id": world["wh1_id"],
                "lines": [{"variant_id": world["variant_id"], "quantity": "1"}],
            }
            return api_client.post(
                f"/api/v1/sales-orders/{order_id}/fulfill",
                json=payload,
                headers={**headers, **idem("pmx-ful")},
            )

        check(
            world,
            expect(["owner", "inventory_manager", "warehouse_staff", "sales_staff"]),
            send,
        )

    def test_imports_run(self, api_client: TestClient, world: dict) -> None:
        csv_body = (
            b"sku,product_name,category_path,unit_code,cost_price,sale_price\n"
            b"PMX-IMP-1,Imported Widget,PMX Root,pcs,1,2\n"
        )

        def send(role: str, headers: dict):
            return api_client.post(
                "/api/v1/imports/products/preview",
                files={"file": ("products.csv", csv_body, "text/csv")},
                headers=headers,
            )

        check(world, expect(["owner", "inventory_manager"]), send)

    def test_audit_read(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            return api_client.get("/api/v1/audit-logs", headers=headers)

        check(world, expect(["owner", "inventory_manager"], success=200), send)

    def test_team_write_owner_only(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            email = f"pmx-extra-{uuid.uuid4().hex[:8]}@example.com"
            return api_client.post(
                f"{ORGS}/{world['org_id']}/invitations",
                json={"email": email, "role": "viewer"},
                headers=headers,
            )

        check(world, expect(["owner"]), send)

    def test_org_profile_write_owner_only(self, api_client: TestClient, world: dict) -> None:
        def send(role: str, headers: dict):
            return api_client.patch(
                f"{ORGS}/{world['org_id']}",
                json={"name": "Permission Matrix Org Renamed"},
                headers=headers,
            )

        check(world, expect(["owner"], success=200), send)