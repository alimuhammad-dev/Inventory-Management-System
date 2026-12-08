"""Phase 6 analytics integration tests (tasks 6.1 verify).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- empty organization -> zeroed metrics and empty arrays, never fabricated data
- two tenants with identical SKUs: each dashboard computed only from own data
- mixed-unit stock presented per unit, never summed across units
- estimate label + organization currency on the stock valuation
- low stock requires a rule (D5); out of stock is on_hand = 0 regardless
- movement trend: daily, zero-filled, default last 14 days; recent movements
- URL-carried filters reproduce the same view for another member (5.10.1(5))
- malformed range / unsupported granularity / oversized range -> 422
- unknown warehouse -> 404; permission surface (all roles; 401/403)
"""
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
DASH = "/api/v1/dashboard/summary"
TREND = "/api/v1/analytics/stock-movements"
LOW = "/api/v1/analytics/low-stock"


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


def make_unit(client: TestClient, th: dict, code: str) -> dict:
    response = client.post("/api/v1/units", json={"code": code, "name": code, "precision": 0}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_product(client: TestClient, th: dict, category_id: str, unit_id: str, name: str, sku: str, cost: str) -> dict:
    response = client.post(
        "/api/v1/products",
        json={
            "category_id": category_id,
            "name": name,
            "attributes": {},
            "variants": [{"sku": sku, "unit_id": unit_id, "cost_price": cost, "sale_price": "25.0000"}],
        },
        headers=th,
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_warehouse(client: TestClient, th: dict, code: str) -> dict:
    response = client.post("/api/v1/warehouses", json={"code": code, "name": code}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def adjust(client: TestClient, th: dict, variant_id: str, warehouse_id: str, quantity: str, key: str):
    payload = {
        "reason": "opening_balance",
        "lines": [{"variant_id": variant_id, "warehouse_id": warehouse_id, "quantity": quantity}],
    }
    return client.post("/api/v1/inventory/adjustments", json=payload, headers={**th, "Idempotency-Key": key})


def reorder_rule(client: TestClient, th: dict, variant_id: str, warehouse_id: str, threshold: str):
    response = client.post(
        "/api/v1/reorder-rules",
        json={
            "variant_id": variant_id,
            "warehouse_id": warehouse_id,
            "threshold": threshold,
            "reorder_quantity": "10",
        },
        headers=th,
    )
    assert response.status_code == 201, response.text
    return response.json()


def analytics_org(client: TestClient, suffix: str):
    """Owner + org + category + pcs unit + one product, ready for stock ops."""
    headers, org = owner_with_org(client, f"an-{suffix}@example.com", f"Analytics Org {suffix}")
    th = tenant_headers(headers, org)
    category = make_category(client, th, f"Cat {suffix}")
    unit = make_unit(client, th, "pcs")
    product = make_product(client, th, category["id"], unit["id"], f"Item {suffix}", f"AN-{suffix}", "10.0000")
    return headers, org, th, category, unit, product


class TestDashboardSummary:
    def test_empty_organization_zeroed(self, api_client: TestClient) -> None:
        headers, org = owner_with_org(api_client, "an-empty@example.com", "Empty Analytics")
        th = tenant_headers(headers, org)
        response = api_client.get(DASH, headers=th)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total_active_skus"] == 0
        assert body["on_hand_by_unit"] == []
        assert body["estimated_stock_value"] == {"amount": "0.0000", "currency": "USD", "label": "estimate"}
        assert body["low_stock_count"] == 0
        assert body["out_of_stock_count"] == 0
        assert body["recent_movements"] == []
        assert body["warehouse_breakdown"] == []
        trend = body["movement_trend"]
        assert len(trend) == 14
        assert all(point["inbound"] == "0.000000" and point["outbound"] == "0.000000" for point in trend)
        dates = [point["date"] for point in trend]
        assert dates == sorted(dates)
        assert dates[-1] == datetime.now(UTC).date().isoformat()

    def test_two_tenants_isolated_with_identical_skus(self, api_client: TestClient) -> None:
        # Tenant A: SKU "AN-SHARED", 8 pcs at cost 10 -> estimated 80.
        headers_a, org_a = owner_with_org(api_client, "an-iso-a@example.com", "Analytics Org iso-a")
        th_a = tenant_headers(headers_a, org_a)
        category_a = make_category(api_client, th_a, "Cat iso-a")
        unit_a = make_unit(api_client, th_a, "pcs")
        product_a = make_product(api_client, th_a, category_a["id"], unit_a["id"], "Widget A", "AN-SHARED", "10.0000")
        warehouse_a = make_warehouse(api_client, th_a, "WH-A")
        assert adjust(api_client, th_a, product_a["variants"][0]["id"], warehouse_a["id"], "8", "an-iso-a-1").status_code == 201
        # Tenant B: identical SKU string "AN-SHARED" (cost 3) plus a second SKU (cost 2).
        headers_b, org_b = owner_with_org(api_client, "an-iso-b@example.com", "Analytics Org iso-b")
        th_b = tenant_headers(headers_b, org_b)
        category_b = make_category(api_client, th_b, "Cat iso-b")
        unit_b = make_unit(api_client, th_b, "pcs")
        product_b1 = make_product(api_client, th_b, category_b["id"], unit_b["id"], "Widget B", "AN-SHARED", "3.0000")
        product_b2 = make_product(api_client, th_b, category_b["id"], unit_b["id"], "Gadget B", "AN-ONLY-B", "2.0000")
        warehouse_b = make_warehouse(api_client, th_b, "WH-B")
        assert adjust(api_client, th_b, product_b1["variants"][0]["id"], warehouse_b["id"], "5", "an-iso-b-1").status_code == 201
        assert adjust(api_client, th_b, product_b2["variants"][0]["id"], warehouse_b["id"], "2", "an-iso-b-2").status_code == 201

        summary_a = api_client.get(DASH, headers=th_a).json()
        assert summary_a["total_active_skus"] == 1
        assert summary_a["on_hand_by_unit"] == [{"unit_code": "pcs", "total_on_hand": "8.000000"}]
        assert summary_a["estimated_stock_value"]["amount"] == "80.0000"
        assert summary_a["low_stock_count"] == 0
        assert summary_a["out_of_stock_count"] == 0
        assert len(summary_a["warehouse_breakdown"]) == 1
        assert summary_a["warehouse_breakdown"][0]["code"] == "WH-A"
        assert summary_a["warehouse_breakdown"][0]["sku_count_with_stock"] == 1
        assert summary_a["warehouse_breakdown"][0]["estimated_value"] == "80.0000"

        summary_b = api_client.get(DASH, headers=th_b).json()
        assert summary_b["total_active_skus"] == 2
        assert summary_b["on_hand_by_unit"] == [{"unit_code": "pcs", "total_on_hand": "7.000000"}]
        assert summary_b["estimated_stock_value"]["amount"] == "19.0000"
        assert summary_b["warehouse_breakdown"][0]["sku_count_with_stock"] == 2

    def test_mixed_units_presented_per_unit(self, api_client: TestClient) -> None:
        headers, org = owner_with_org(api_client, "an-mixed@example.com", "Mixed Units")
        th = tenant_headers(headers, org)
        category = make_category(api_client, th, "Cat mixed")
        kg = make_unit(api_client, th, "kg")
        pcs = make_unit(api_client, th, "pcs")
        heavy = make_product(api_client, th, category["id"], kg["id"], "Heavy", "AN-KG-1", "4.0000")
        light = make_product(api_client, th, category["id"], pcs["id"], "Light", "AN-PC-1", "2.0000")
        warehouse = make_warehouse(api_client, th, "WH-M")
        assert adjust(api_client, th, heavy["variants"][0]["id"], warehouse["id"], "2.5", "an-mixed-1").status_code == 201
        assert adjust(api_client, th, light["variants"][0]["id"], warehouse["id"], "6", "an-mixed-2").status_code == 201

        body = api_client.get(DASH, headers=th).json()
        # Grouped per unit (kg < pcs by code), never a single mixed-unit total.
        assert body["on_hand_by_unit"] == [
            {"unit_code": "kg", "total_on_hand": "2.500000"},
            {"unit_code": "pcs", "total_on_hand": "6.000000"},
        ]
        # Valuation still sums money across units: 2.5*4 + 6*2 = 22.
        assert body["estimated_stock_value"]["amount"] == "22.0000"
        breakdown_units = body["warehouse_breakdown"][0]["on_hand_by_unit"]
        assert breakdown_units == body["on_hand_by_unit"]

    def test_low_and_out_of_stock_counts(self, api_client: TestClient) -> None:
        headers, org = owner_with_org(api_client, "an-low@example.com", "Low Stock")
        th = tenant_headers(headers, org)
        category = make_category(api_client, th, "Cat low")
        unit = make_unit(api_client, th, "pcs")
        warehouse = make_warehouse(api_client, th, "WH-L")
        variants = [
            make_product(api_client, th, category["id"], unit["id"], f"Item {i}", f"AN-LOW-{i}", "1.0000")["variants"][0]["id"]
            for i in range(1, 5)
        ]
        # v1: rule 10, on_hand 8 -> low. v2: no rule, on_hand 0 -> out only.
        # v3: rule 5, on_hand 5 -> low (boundary: <=). v4: rule 10, on_hand 12 -> fine.
        reorder_rule(api_client, th, variants[0], warehouse["id"], "10")
        reorder_rule(api_client, th, variants[2], warehouse["id"], "5")
        reorder_rule(api_client, th, variants[3], warehouse["id"], "10")
        assert adjust(api_client, th, variants[0], warehouse["id"], "8", "an-low-1").status_code == 201
        assert adjust(api_client, th, variants[1], warehouse["id"], "1", "an-low-2").status_code == 201
        assert adjust(api_client, th, variants[1], warehouse["id"], "-1", "an-low-3").status_code == 201
        assert adjust(api_client, th, variants[2], warehouse["id"], "5", "an-low-4").status_code == 201
        assert adjust(api_client, th, variants[3], warehouse["id"], "12", "an-low-5").status_code == 201

        body = api_client.get(DASH, headers=th).json()
        assert body["low_stock_count"] == 2
        assert body["out_of_stock_count"] == 1

        low = api_client.get(LOW, headers=th)
        assert low.status_code == 200, low.text
        assert low.json()["total"] == 2
        assert {item["sku"] for item in low.json()["items"]} == {"AN-LOW-1", "AN-LOW-3"}
        # Paginated.
        page = api_client.get(LOW, params={"limit": 1}, headers=th).json()
        assert page["total"] == 2 and len(page["items"]) == 1

    def test_movement_trend_and_recent_movements(self, api_client: TestClient) -> None:
        _, _, th, _, _, product = analytics_org(api_client, "trend")
        warehouse = make_warehouse(api_client, th, "WH-T")
        variant = product["variants"][0]["id"]
        assert adjust(api_client, th, variant, warehouse["id"], "10", "an-trend-1").status_code == 201
        assert adjust(api_client, th, variant, warehouse["id"], "-4", "an-trend-2").status_code == 201

        body = api_client.get(DASH, headers=th).json()
        trend = body["movement_trend"]
        assert len(trend) == 14
        assert trend[-1]["date"] == datetime.now(UTC).date().isoformat()
        assert trend[-1]["inbound"] == "10.000000"
        assert trend[-1]["outbound"] == "4.000000"
        assert all(point["inbound"] == "0.000000" for point in trend[:-1])
        recent = body["recent_movements"]
        assert len(recent) == 2
        assert recent[0]["quantity"] == "-4.000000"
        assert recent[1]["quantity"] == "10.000000"
        assert {item["type"] for item in recent} == {"adjustment"}

        trend_response = api_client.get(TREND, headers=th)
        assert trend_response.status_code == 200, trend_response.text
        trend_body = trend_response.json()
        assert trend_body["granularity"] == "day"
        assert len(trend_body["points"]) == 14
        assert trend_body["points"][-1]["inbound"] == "10.000000"

    def test_warehouse_filter_and_shared_url_reproduction(self, api_client: TestClient) -> None:
        headers, org, th, _, _, product = analytics_org(api_client, "share")
        variant = product["variants"][0]["id"]
        wh1 = make_warehouse(api_client, th, "WH-1")
        wh2 = make_warehouse(api_client, th, "WH-2")
        assert adjust(api_client, th, variant, wh1["id"], "5", "an-share-1").status_code == 201
        assert adjust(api_client, th, variant, wh2["id"], "3", "an-share-2").status_code == 201

        now = datetime.now(UTC)
        query = {
            "from": (now - timedelta(days=1)).isoformat(),
            "to": (now + timedelta(days=1)).isoformat(),
            "warehouseId": wh1["id"],
        }
        owner_view = api_client.get(DASH, params=query, headers=th)
        assert owner_view.status_code == 200, owner_view.text
        body = owner_view.json()
        assert body["on_hand_by_unit"] == [{"unit_code": "pcs", "total_on_hand": "5.000000"}]
        assert body["estimated_stock_value"]["amount"] == "50.0000"
        assert [item["code"] for item in body["warehouse_breakdown"]] == ["WH-1"]

        # Another authorized member reproduces the same filtered view (5.10.1(5)).
        viewer_headers = invite_member(api_client, headers, org, "an-share-viewer@example.com", "viewer")
        viewer_view = api_client.get(DASH, params=query, headers=viewer_headers)
        assert viewer_view.status_code == 200, viewer_view.text
        assert viewer_view.json() == body

        # Unknown warehouse -> 404; unfiltered view spans both warehouses.
        missing = api_client.get(DASH, params={"warehouseId": "00000000-0000-0000-0000-000000000000"}, headers=th)
        assert missing.status_code == 404
        unfiltered = api_client.get(DASH, headers=th).json()
        assert unfiltered["on_hand_by_unit"] == [{"unit_code": "pcs", "total_on_hand": "8.000000"}]
        assert [item["code"] for item in unfiltered["warehouse_breakdown"]] == ["WH-1", "WH-2"]

    def test_malformed_range_and_granularity_422(self, api_client: TestClient) -> None:
        _, _, th, _, _, _ = analytics_org(api_client, "range")
        backwards = api_client.get(
            DASH,
            params={"from": "2026-12-07T00:00:00Z", "to": "2026-12-06T00:00:00Z"},
            headers=th,
        )
        assert backwards.status_code == 422
        assert backwards.json()["error"]["code"] == "invalid_input"
        oversized = api_client.get(
            DASH,
            params={"from": "2020-01-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"},
            headers=th,
        )
        assert oversized.status_code == 422
        bad_granularity = api_client.get(TREND, params={"granularity": "week"}, headers=th)
        assert bad_granularity.status_code == 422
        assert bad_granularity.json()["error"]["code"] == "invalid_input"
        trend_backwards = api_client.get(
            TREND,
            params={"from": "2026-12-07T00:00:00Z", "to": "2026-12-06T00:00:00Z"},
            headers=th,
        )
        assert trend_backwards.status_code == 422

    def test_permission_surface(self, api_client: TestClient) -> None:
        headers, org, _th, _, _, _ = analytics_org(api_client, "perm")
        # analytics.view is granted to every role (design §2.1.2 matrix).
        viewer_headers = invite_member(api_client, headers, org, "an-perm-viewer@example.com", "viewer")
        for url in (DASH, TREND, LOW):
            response = api_client.get(url, headers=viewer_headers)
            assert response.status_code == 200, url
        # Unauthenticated -> 401; non-member org context -> 403.
        assert api_client.get(DASH).status_code == 401
        stranger = register(api_client, "an-stranger@example.com")
        stranger_headers = tenant_headers(auth_headers(stranger), org)
        response = api_client.get(DASH, headers=stranger_headers)
        assert response.status_code == 403


@pytest.mark.parametrize("url,tag", [(DASH, "summary"), (TREND, "trend")])
def test_naive_datetime_params_accepted(api_client: TestClient, url: str, tag: str) -> None:
    """Date-only (naive) params must not 500 — treated as UTC."""
    _, _, th, _, _, _ = analytics_org(api_client, f"naive-{tag}")
    response = api_client.get(url, params={"from": "2026-12-01", "to": "2026-12-07"}, headers=th)
    assert response.status_code == 200, response.text