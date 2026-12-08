"""Phase 3 catalog integration tests (tasks 3.1-3.5 verify).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- categories: NULL-safe root sibling uniqueness, cycle detection, tree, archive
- attribute definitions: uniqueness, single_select options, all four data types
- units: uniqueness, precision bounds
- products/variants: >=1 variant, SKU uniqueness per tenant, exact decimal
  readback, cross-tenant references -> 404, composite FK at the DB level
- parties/warehouses: tenant-scoped uniqueness, archive keeps rows viewable
- variant<->supplier links
- 403 permission surface + mass-assignment prevention
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"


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


def make_category(client: TestClient, th: dict, name: str, parent_id: str | None = None) -> dict:
    payload = {"name": name}
    if parent_id is not None:
        payload["parent_id"] = parent_id
    response = client.post("/api/v1/categories", json=payload, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_unit(client: TestClient, th: dict, code: str = "pcs", name: str = "Pieces", precision: int = 0) -> dict:
    response = client.post("/api/v1/units", json={"code": code, "name": name, "precision": precision}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_product(client: TestClient, th: dict, category_id: str, unit_id: str, name: str, sku: str) -> dict:
    response = client.post(
        "/api/v1/products",
        json={
            "category_id": category_id,
            "name": name,
            "attributes": {},
            "variants": [
                {"sku": sku, "unit_id": unit_id, "cost_price": "10.0000", "sale_price": "25.0000"}
            ],
        },
        headers=th,
    )
    assert response.status_code == 201, response.text
    return response.json()


def catalog_owner(client: TestClient, suffix: str):
    """Owner + org + one category + one unit, ready for product creation."""
    headers, org = owner_with_org(client, f"cat-{suffix}@example.com", f"Cat Org {suffix}")
    th = tenant_headers(headers, org)
    category = make_category(client, th, f"Root {suffix}")
    unit = make_unit(client, th)
    return th, org, category, unit


class TestCategories:
    def test_root_sibling_uniqueness_null_safe(self, api_client: TestClient) -> None:
        th, _, _, _ = catalog_owner(api_client, "cat1")
        make_category(api_client, th, "Apparel")
        duplicate = api_client.post("/api/v1/categories", json={"name": "Apparel"}, headers=th)
        assert duplicate.status_code == 409
        # Same name under a different parent is fine.
        parent = make_category(api_client, th, "Seasonal")
        child = api_client.post("/api/v1/categories", json={"name": "Apparel", "parent_id": parent["id"]}, headers=th)
        assert child.status_code == 201

    def test_tree_and_cycle_detection(self, api_client: TestClient) -> None:
        th, _, _, _ = catalog_owner(api_client, "cat2")
        root = make_category(api_client, th, "Electronics")
        child = make_category(api_client, th, "Laptops", parent_id=root["id"])
        grandchild = make_category(api_client, th, "Gaming", parent_id=child["id"])
        tree = api_client.get("/api/v1/categories/tree", headers=th).json()
        assert len(tree) == 2  # "Root cat2" + "Electronics"
        electronics = next(node for node in tree if node["id"] == root["id"])
        assert [node["id"] for node in electronics["children"]] == [child["id"]]
        assert [node["id"] for node in electronics["children"][0]["children"]] == [grandchild["id"]]
        # Moving a category under its own descendant -> 422 (cycle).
        cycle = api_client.patch(f"/api/v1/categories/{root['id']}", json={"parent_id": grandchild["id"]}, headers=th)
        assert cycle.status_code == 422
        # Moving to itself is also a cycle.
        self_cycle = api_client.patch(f"/api/v1/categories/{root['id']}", json={"parent_id": root["id"]}, headers=th)
        assert self_cycle.status_code == 422
        # Explicit null moves to the root.
        moved = api_client.patch(f"/api/v1/categories/{child['id']}", json={"parent_id": None}, headers=th)
        assert moved.status_code == 200
        assert moved.json()["parent_id"] is None

    def test_archive_never_deletes_and_search(self, api_client: TestClient) -> None:
        th, _, _, _ = catalog_owner(api_client, "cat3")
        category = make_category(api_client, th, "Toys")
        make_category(api_client, th, "Toothpaste")
        archived = api_client.post(f"/api/v1/categories/{category['id']}/archive", headers=th)
        assert archived.status_code == 204
        # Still viewable, now with archived status.
        listing = api_client.get("/api/v1/categories", params={"status": "archived"}, headers=th)
        assert [item["id"] for item in listing.json()["items"]] == [category["id"]]
        # Case-insensitive search.
        found = api_client.get("/api/v1/categories", params={"q": "TOOTH"}, headers=th)
        assert found.status_code == 200
        assert [item["name"] for item in found.json()["items"]] == ["Toothpaste"]

    def test_cross_tenant_category_404(self, api_client: TestClient) -> None:
        th_a, _, _, _ = catalog_owner(api_client, "cat4a")
        th_b, _, _, _ = catalog_owner(api_client, "cat4b")
        category_a = make_category(api_client, th_a, "Secret A")

        renamed = api_client.patch(f"/api/v1/categories/{category_a['id']}", json={"name": "Stolen"}, headers=th_b)
        assert renamed.status_code == 404
        # Nonexistent parent in another tenant -> 404, never 201.
        stolen_child = api_client.post(
            "/api/v1/categories", json={"name": "Stolen", "parent_id": category_a["id"]}, headers=th_b
        )
        assert stolen_child.status_code == 404


class TestAttributeDefinitions:
    def _define(self, client, th, category_id, key, data_type, **kwargs):
        payload = {"category_id": category_id, "key": key, "label": key.title(), "data_type": data_type}
        payload.update(kwargs)
        return client.post("/api/v1/attribute-definitions", json=payload, headers=th)

    def test_all_four_types_valid_and_invalid(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "attr1")
        cid = category["id"]
        assert self._define(api_client, th, cid, "material", "text").status_code == 201
        assert self._define(api_client, th, cid, "weight_kg", "number").status_code == 201
        assert self._define(api_client, th, cid, "organic", "boolean").status_code == 201
        select = self._define(api_client, th, cid, "size", "single_select", options=["S", "M", "L"])
        assert select.status_code == 201
        # single_select without options -> 422.
        bad_select = self._define(api_client, th, cid, "color", "single_select")
        assert bad_select.status_code == 422
        # Duplicate (category, key) -> 409.
        duplicate = self._define(api_client, th, cid, "material", "text")
        assert duplicate.status_code == 409

        base = {"category_id": cid, "variants": [{"sku": "X", "unit_id": unit["id"], "cost_price": "1.0000", "sale_price": "2.0000"}]}
        # Valid values for all four types.
        valid = api_client.post(
            "/api/v1/products",
            json={**base, "name": "Good", "attributes": {"material": "wool", "weight_kg": 1.5, "organic": True, "size": "M"}},
            headers=th,
        )
        assert valid.status_code == 201, valid.text
        # One invalid case per type, each naming the attribute.
        cases = [
            ({"material": 12}, "attributes.material"),
            ({"weight_kg": "heavy"}, "attributes.weight_kg"),
            ({"organic": "yes"}, "attributes.organic"),
            ({"size": "XXL"}, "attributes.size"),
            ({"unknown_key": "x"}, "attributes.unknown_key"),
        ]
        for attributes, field in cases:
            response = api_client.post("/api/v1/products", json={**base, "name": "Bad", "attributes": attributes}, headers=th)
            assert response.status_code == 422
            assert response.json()["error"]["details"][0]["field"] == field

    def test_required_attribute_missing(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "attr2")
        defined = self._define(api_client, th, category["id"], "brand", "text", required=True)
        assert defined.status_code == 201
        response = api_client.post(
            "/api/v1/products",
            json={
                "category_id": category["id"],
                "name": "NoBrand",
                "attributes": {},
                "variants": [{"sku": "NB-1", "unit_id": unit["id"], "cost_price": "1.0000", "sale_price": "2.0000"}],
            },
            headers=th,
        )
        assert response.status_code == 422
        assert response.json()["error"]["details"][0]["field"] == "attributes.brand"

    def test_archive_and_options_update(self, api_client: TestClient) -> None:
        th, _, category, _ = catalog_owner(api_client, "attr3")
        definition = self._define(api_client, th, category["id"], "grade", "single_select", options=["A", "B"])
        assert definition.status_code == 201
        did = definition.json()["id"]
        patched = api_client.patch(f"/api/v1/attribute-definitions/{did}", json={"options": ["A", "B", "C"]}, headers=th)
        assert patched.status_code == 200
        assert patched.json()["options"] == ["A", "B", "C"]
        # Empty options for single_select -> 422.
        bad = api_client.patch(f"/api/v1/attribute-definitions/{did}", json={"options": []}, headers=th)
        assert bad.status_code == 422
        archived = api_client.post(f"/api/v1/attribute-definitions/{did}/archive", headers=th)
        assert archived.status_code == 204
        listing = api_client.get("/api/v1/attribute-definitions", params={"category_id": category["id"]}, headers=th)
        assert listing.json()["items"][0]["status"] == "archived"


class TestUnits:
    def test_unique_code_and_patch(self, api_client: TestClient) -> None:
        th, _, _, _ = catalog_owner(api_client, "unit1")
        make_unit(api_client, th, code="kg", name="Kilogram", precision=3)
        duplicate = api_client.post("/api/v1/units", json={"code": "kg", "name": "Kilograms", "precision": 0}, headers=th)
        assert duplicate.status_code == 409
        # precision bounds enforced by the schema.
        too_big = api_client.post("/api/v1/units", json={"code": "l", "name": "Litre", "precision": 7}, headers=th)
        assert too_big.status_code == 422
        listing = api_client.get("/api/v1/units", params={"q": "KILO"}, headers=th)
        assert listing.json()["total"] == 1
        unit_id = listing.json()["items"][0]["id"]
        patched = api_client.patch(f"/api/v1/units/{unit_id}", json={"precision": 2}, headers=th)
        assert patched.status_code == 200
        assert patched.json()["precision"] == 2

    def test_cross_tenant_unit_404_on_product(self, api_client: TestClient) -> None:
        th_a, _, category_a, _ = catalog_owner(api_client, "unit2a")
        _th_b, _, _, unit_b = catalog_owner(api_client, "unit2b")
        response = api_client.post(
            "/api/v1/products",
            json={
                "category_id": category_a["id"],
                "name": "CrossUnit",
                "attributes": {},
                "variants": [{"sku": "CU-1", "unit_id": unit_b["id"], "cost_price": "1.0000", "sale_price": "2.0000"}],
            },
            headers=th_a,
        )
        assert response.status_code == 404


class TestProductsVariants:
    def test_variant_invariant_and_sku_uniqueness(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "prod1")
        # >=1 variant required in the create request (spec §5.4.1(5)).
        empty = api_client.post(
            "/api/v1/products",
            json={"category_id": category["id"], "name": "NoVariants", "attributes": {}, "variants": []},
            headers=th,
        )
        assert empty.status_code == 422
        product = make_product(api_client, th, category["id"], unit["id"], "Sweater", "SW-001")
        assert len(product["variants"]) == 1
        # Duplicate SKU in the same org -> 409 identifying the SKU.
        duplicate = api_client.post(
            "/api/v1/products",
            json={
                "category_id": category["id"],
                "name": "Copy",
                "attributes": {},
                "variants": [{"sku": "SW-001", "unit_id": unit["id"], "cost_price": "1.0000", "sale_price": "2.0000"}],
            },
            headers=th,
        )
        assert duplicate.status_code == 409
        assert "SW-001" in duplicate.json()["error"]["message"]

    def test_identical_sku_accepted_in_second_org(self, api_client: TestClient) -> None:
        th_a, _, category_a, unit_a = catalog_owner(api_client, "prod2a")
        th_b, _, category_b, unit_b = catalog_owner(api_client, "prod2b")
        make_product(api_client, th_a, category_a["id"], unit_a["id"], "A Widget", "SHARED-SKU")
        product_b = make_product(api_client, th_b, category_b["id"], unit_b["id"], "B Widget", "SHARED-SKU")
        assert product_b["variants"][0]["sku"] == "SHARED-SKU"

    def test_prices_read_back_exactly(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "prod3")
        response = api_client.post(
            "/api/v1/products",
            json={
                "category_id": category["id"],
                "name": "Precise",
                "attributes": {},
                "variants": [
                    {"sku": "P-1", "unit_id": unit["id"], "cost_price": "1234.5678", "sale_price": "0.0099"}
                ],
            },
            headers=th,
        )
        assert response.status_code == 201
        variant = response.json()["variants"][0]
        assert variant["cost_price"] == "1234.5678"
        assert variant["sale_price"] == "0.0099"

    def test_cross_tenant_category_404_on_product(self, api_client: TestClient) -> None:
        th_a, _, _, unit_a = catalog_owner(api_client, "prod4a")
        _th_b, _, category_b, _ = catalog_owner(api_client, "prod4b")
        response = api_client.post(
            "/api/v1/products",
            json={
                "category_id": category_b["id"],
                "name": "Stolen",
                "attributes": {},
                "variants": [{"sku": "ST-1", "unit_id": unit_a["id"], "cost_price": "1.0000", "sale_price": "2.0000"}],
            },
            headers=th_a,
        )
        assert response.status_code == 404

    def test_composite_fk_rejects_cross_tenant_parent(
        self, api_client: TestClient, test_db_engine: Engine
    ) -> None:
        headers_a, org_a = owner_with_org(api_client, "fk-a@example.com", "FK Alpha")
        headers_b, org_b = owner_with_org(api_client, "fk-b@example.com", "FK Beta")
        category_a = make_category(api_client, tenant_headers(headers_a, org_a), "A Root")
        b_user_id = api_client.get(f"{AUTH}/me", headers=headers_b).json()["user"]["id"]
        with test_db_engine.connect() as connection:
            connection.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": b_user_id})
            connection.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_b["id"]})
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO categories (organization_id, parent_id, name) "
                        "VALUES (:oid, :parent, 'Stolen Parent')"
                    ),
                    {"oid": org_b["id"], "parent": category_a["id"]},
                )
            connection.rollback()

    def test_variant_lifecycle(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "prod5")
        product = make_product(api_client, th, category["id"], unit["id"], "Shirt", "SH-001")
        variant_id = product["variants"][0]["id"]
        added = api_client.post(
            f"/api/v1/products/{product['id']}/variants",
            json={"sku": "SH-002", "unit_id": unit["id"], "cost_price": "5.0000", "sale_price": "9.0000"},
            headers=th,
        )
        assert added.status_code == 201
        # Archiving the last active variant -> 409; archive the other first.
        assert api_client.post(f"/api/v1/variants/{variant_id}/archive", headers=th).status_code == 204
        last = api_client.post(f"/api/v1/variants/{added.json()['id']}/archive", headers=th)
        assert last.status_code == 409
        # Archived variant remains viewable on the product.
        variants = api_client.get(f"/api/v1/products/{product['id']}/variants", headers=th).json()
        assert {variant["status"] for variant in variants} == {"active", "archived"}
        # SKU update with a duplicate -> 409.
        conflict = api_client.patch(f"/api/v1/variants/{added.json()['id']}", json={"sku": "SH-001"}, headers=th)
        assert conflict.status_code == 409

    def test_product_search_by_sku_and_category_filter(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "prod6")
        other = make_category(api_client, th, "Other")
        make_product(api_client, th, category["id"], unit["id"], "Merino Sweater", "MRN-01")
        make_product(api_client, th, other["id"], unit["id"], "Cotton Tee", "TEE-01")
        by_sku = api_client.get("/api/v1/products", params={"q": "mrn"}, headers=th)
        assert [item["name"] for item in by_sku.json()["items"]] == ["Merino Sweater"]
        by_category = api_client.get("/api/v1/products", params={"category_id": other["id"]}, headers=th)
        assert [item["name"] for item in by_category.json()["items"]] == ["Cotton Tee"]

    def test_archived_product_remains_viewable(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "prod7")
        product = make_product(api_client, th, category["id"], unit["id"], "Old Model", "OLD-1")
        assert api_client.post(f"/api/v1/products/{product['id']}/archive", headers=th).status_code == 204
        detail = api_client.get(f"/api/v1/products/{product['id']}", headers=th)
        assert detail.status_code == 200
        assert detail.json()["status"] == "archived"
        assert len(detail.json()["variants"]) == 1  # history intact


class TestPartiesWarehouses:
    def test_party_crud_and_archive(self, api_client: TestClient) -> None:
        th, _, _, _ = catalog_owner(api_client, "party1")
        supplier = api_client.post(
            "/api/v1/suppliers", json={"name": "Acme Corp", "email": "acme@example.com"}, headers=th
        )
        assert supplier.status_code == 201
        sid = supplier.json()["id"]
        patched = api_client.patch(f"/api/v1/suppliers/{sid}", json={"phone": "+1 555"}, headers=th)
        assert patched.status_code == 200
        assert patched.json()["phone"] == "+1 555"
        assert api_client.post(f"/api/v1/suppliers/{sid}/archive", headers=th).status_code == 204
        # Archived party remains viewable (historical references intact).
        listing = api_client.get("/api/v1/suppliers", params={"q": "acme"}, headers=th)
        assert listing.json()["items"][0]["status"] == "archived"
        # Name required -> 422.
        missing = api_client.post("/api/v1/suppliers", json={"email": "x@example.com"}, headers=th)
        assert missing.status_code == 422
        customer = api_client.post("/api/v1/customers", json={"name": "Buyer Inc"}, headers=th)
        assert customer.status_code == 201

    def test_warehouse_code_tenant_scoped(self, api_client: TestClient) -> None:
        th_a, _, _, _ = catalog_owner(api_client, "wh1a")
        th_b, _, _, _ = catalog_owner(api_client, "wh1b")
        created = api_client.post("/api/v1/warehouses", json={"code": "MAIN", "name": "Main"}, headers=th_a)
        assert created.status_code == 201
        duplicate = api_client.post("/api/v1/warehouses", json={"code": "MAIN", "name": "Main"}, headers=th_a)
        assert duplicate.status_code == 409
        # Identical code accepted in another org.
        other = api_client.post("/api/v1/warehouses", json={"code": "MAIN", "name": "Their Main"}, headers=th_b)
        assert other.status_code == 201
        assert api_client.post(f"/api/v1/warehouses/{created.json()['id']}/archive", headers=th_a).status_code == 204
        viewable = api_client.get(f"/api/v1/warehouses/{created.json()['id']}", headers=th_a)
        assert viewable.json()["status"] == "archived"

    def test_variant_supplier_links(self, api_client: TestClient) -> None:
        th, _, category, unit = catalog_owner(api_client, "link1")
        product = make_product(api_client, th, category["id"], unit["id"], "Linked", "LNK-1")
        variant_id = product["variants"][0]["id"]
        supplier = api_client.post("/api/v1/suppliers", json={"name": "Parts Co"}, headers=th).json()
        linked = api_client.post(
            f"/api/v1/variants/{variant_id}/suppliers",
            json={"supplier_id": supplier["id"], "supplier_sku": "PC-9", "lead_time_days": 5},
            headers=th,
        )
        assert linked.status_code == 201
        assert linked.json()["supplier_name"] == "Parts Co"
        # Duplicate link -> 409.
        duplicate = api_client.post(f"/api/v1/variants/{variant_id}/suppliers", json={"supplier_id": supplier["id"]}, headers=th)
        assert duplicate.status_code == 409
        # Negative lead time -> 422 (schema).
        other_supplier = api_client.post("/api/v1/suppliers", json={"name": "Alt Co"}, headers=th).json()
        negative = api_client.post(
            f"/api/v1/variants/{variant_id}/suppliers",
            json={"supplier_id": other_supplier["id"], "lead_time_days": -1},
            headers=th,
        )
        assert negative.status_code == 422
        # Unlink: 204 then 404 on repeat.
        assert api_client.delete(f"/api/v1/variants/{variant_id}/suppliers/{supplier['id']}", headers=th).status_code == 204
        assert api_client.delete(f"/api/v1/variants/{variant_id}/suppliers/{supplier['id']}", headers=th).status_code == 404

    def test_cross_tenant_supplier_link_404(self, api_client: TestClient) -> None:
        th_a, _, category_a, unit_a = catalog_owner(api_client, "link2a")
        th_b, _, _, _ = catalog_owner(api_client, "link2b")
        product = make_product(api_client, th_a, category_a["id"], unit_a["id"], "A Product", "AP-1")
        supplier_b = api_client.post("/api/v1/suppliers", json={"name": "B Supplier"}, headers=th_b).json()
        response = api_client.post(
            f"/api/v1/variants/{product['variants'][0]['id']}/suppliers",
            json={"supplier_id": supplier_b["id"]},
            headers=th_a,
        )
        assert response.status_code == 404


class TestPermissionSurface:
    """403 surface: one representative mutation per resource denied to each
    non-permitted role; every role can read; mass assignment prevented."""

    ROLES = ("owner", "inventory_manager", "warehouse_staff", "purchasing_staff", "sales_staff", "viewer")

    def test_write_surface_per_role(self, api_client: TestClient) -> None:
        headers, org = owner_with_org(api_client, "perm-owner@example.com", "Perm Org")
        th_owner = tenant_headers(headers, org)
        category = make_category(api_client, th_owner, "Perm Cat")
        unit = make_unit(api_client, th_owner)
        product = make_product(api_client, th_owner, category["id"], unit["id"], "Perm Product", "PRM-1")
        variant_id = product["variants"][0]["id"]

        # permission -> (endpoint factory, expected-allowed roles); factories take a
        # unique per-role tag so successful creations never collide across roles.
        cases = [
            ("catalog.write", lambda th, tag: api_client.post("/api/v1/categories", json={"name": f"X-{tag}"}, headers=th),
             {"owner", "inventory_manager"}),
            ("catalog.write", lambda th, tag: api_client.post(
                "/api/v1/units", json={"code": f"m-{tag}", "name": "Metre", "precision": 0}, headers=th),
             {"owner", "inventory_manager"}),
            ("catalog.write", lambda th, tag: api_client.post(
                "/api/v1/products",
                json={"category_id": category["id"], "name": f"P-{tag}", "attributes": {},
                      "variants": [{"sku": f"PRM-{tag}", "unit_id": unit["id"], "cost_price": "1.0000", "sale_price": "2.0000"}]},
                headers=th),
             {"owner", "inventory_manager"}),
            ("warehouses.write", lambda th, tag: api_client.post(
                "/api/v1/warehouses", json={"code": f"W-{tag}", "name": "Wh"}, headers=th),
             {"owner", "inventory_manager"}),
            ("suppliers.write", lambda th, tag: api_client.post(
                "/api/v1/suppliers", json={"name": f"S-{tag}"}, headers=th),
             {"owner", "inventory_manager", "purchasing_staff"}),
            ("customers.write", lambda th, tag: api_client.post(
                "/api/v1/customers", json={"name": f"C-{tag}"}, headers=th),
             {"owner", "inventory_manager", "sales_staff"}),
        ]
        for role in self.ROLES:
            th = invite_member(api_client, headers, org, f"perm-member-{role}@example.com", role)
            for permission, action, allowed in cases:
                response = action(th, role)
                if role in allowed:
                    assert response.status_code == 201, (role, permission, response.text)
                else:
                    assert response.status_code == 403, (role, permission, response.text)
            # All roles can read every catalog list endpoint.
            for path in ("/categories", "/attribute-definitions", "/units", "/products", "/suppliers", "/customers", "/warehouses"):
                assert api_client.get(f"/api/v1{path}", headers=th).status_code == 200, (role, path)
            # Reads of a specific entity too.
            assert api_client.get(f"/api/v1/products/{product['id']}", headers=th).status_code == 200
            assert api_client.get(f"/api/v1/variants/{variant_id}/suppliers", headers=th).status_code == 200

    def test_mass_assignment_rejected(self, api_client: TestClient) -> None:
        th, _, _, _ = catalog_owner(api_client, "mass1")
        # organization_id in the payload -> 422 (unknown field, never assignable).
        response = api_client.post(
            "/api/v1/categories", json={"name": "Evil", "organization_id": "00000000-0000-0000-0000-000000000000"}, headers=th
        )
        assert response.status_code == 422
        role_response = api_client.post(
            "/api/v1/categories", json={"name": "Evil2", "role": "owner"}, headers=th
        )
        assert role_response.status_code == 422

    def test_tenant_context_required(self, api_client: TestClient) -> None:
        headers, _ = owner_with_org(api_client, "ctx-cat@example.com", "Ctx Cat Org")
        response = api_client.get("/api/v1/categories", headers=headers)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "organization_context_required"