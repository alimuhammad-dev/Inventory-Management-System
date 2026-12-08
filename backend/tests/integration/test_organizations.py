from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

AUTH = "/api/v1/auth"
API = "/api/v1/organizations"


def register(client: TestClient, email: str):
    return client.post(f"{AUTH}/register", json={"email": email, "password": "GoodPass1234"})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def create_org(client: TestClient, headers: dict, **overrides):
    body = {"name": "Acme Supplies", "currency": "usd", "timezone": "America/New_York"}
    body.update(overrides)
    return client.post(API, json=body, headers=headers)


def member_org(client: TestClient, owner_email: str, name: str = "Acme Supplies", **overrides):
    """Register a user and create one organization; returns (auth_headers, org_body)."""
    owner = register(client, owner_email)
    headers = auth_headers(owner)
    response = create_org(client, headers, name=name, **overrides)
    assert response.status_code == 201, response.text
    return headers, response.json()


class TestCreateOrganization:
    def test_create_returns_owner_membership(self, api_client: TestClient) -> None:
        headers, org = member_org(api_client, "owner1@example.com", name="Owner One Supplies")
        assert org["role"] == "owner"
        assert org["status"] == "active"
        assert org["slug"] == "owner-one-supplies"
        assert org["currency"] == "USD"  # normalized to upper case
        me = api_client.get(f"{AUTH}/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["memberships"][0]["organization_id"] == org["id"]

    def test_create_is_atomic_settings_row_exists(self, api_client: TestClient, test_db_engine: Engine) -> None:
        _, org = member_org(api_client, "atomic@example.com", name="Atomic Co")
        with test_db_engine.connect() as connection:
            connection.execute(
                text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org["id"]}
            )
            row = connection.execute(
                text("SELECT allow_negative_stock FROM organization_settings WHERE organization_id = :oid"),
                {"oid": org["id"]},
            ).first()
            connection.rollback()
        assert row is not None
        assert row[0] is False

    def test_missing_name_rejected_with_field_detail(self, api_client: TestClient) -> None:
        owner = register(api_client, "fields@example.com")
        response = api_client.post(
            API, json={"currency": "USD", "timezone": "UTC"}, headers=auth_headers(owner)
        )
        assert response.status_code == 422
        fields = {d["field"] for d in response.json()["error"]["details"]}
        assert "name" in fields

    def test_invalid_timezone_rejected(self, api_client: TestClient) -> None:
        owner = register(api_client, "tz@example.com")
        response = create_org(api_client, auth_headers(owner), name="TZ Co", timezone="Not/AZone")
        assert response.status_code == 422
        assert any(d["field"] == "timezone" for d in response.json()["error"]["details"])

    def test_invalid_slug_rejected(self, api_client: TestClient) -> None:
        owner = register(api_client, "slug@example.com")
        response = create_org(api_client, auth_headers(owner), name="Slug Co", slug="Not A Slug!")
        assert response.status_code == 422

    def test_requires_authentication(self, api_client: TestClient) -> None:
        response = api_client.post(API, json={"name": "X Co", "currency": "USD", "timezone": "UTC"})
        assert response.status_code == 401


class TestSlugHandling:
    def test_explicit_slug_collision_returns_409_without_partial_records(
        self, api_client: TestClient
    ) -> None:
        member_org(api_client, "slug-a@example.com", name="Slug Taken", slug="taken-slug")
        other = register(api_client, "slug-b@example.com")
        other_headers = auth_headers(other)
        response = create_org(api_client, other_headers, name="Slug Second", slug="taken-slug")
        assert response.status_code == 409
        # The failed onboarding must not leave a membership behind.
        me = api_client.get(f"{AUTH}/me", headers=other_headers)
        assert me.json()["memberships"] == []

    def test_slug_derived_with_suffix_on_collision(self, api_client: TestClient) -> None:
        member_org(api_client, "derive-a@example.com", name="Derive Collision")
        _, org_b = member_org(api_client, "derive-b@example.com", name="Derive Collision")
        assert org_b["slug"] == "derive-collision-2"


class TestOrganizationReads:
    def test_list_shows_only_own_memberships(self, api_client: TestClient) -> None:
        headers_a, _ = member_org(api_client, "list-a@example.com", name="List Alpha")
        member_org(api_client, "list-b@example.com", name="List Beta")
        second = create_org(api_client, headers_a, name="Beta LLC", currency="EUR", timezone="UTC")
        assert second.status_code == 201
        listing = api_client.get(API, headers=headers_a)
        assert listing.status_code == 200
        slugs = {item["slug"] for item in listing.json()}
        assert slugs == {"list-alpha", "beta-llc"}

    def test_get_by_id_404_for_non_member(self, api_client: TestClient) -> None:
        _, org_a = member_org(api_client, "get-a@example.com", name="Get Alpha")
        other = register(api_client, "get-b@example.com")
        response = api_client.get(f"{API}/{org_a['id']}", headers=auth_headers(other))
        assert response.status_code == 404

    def test_get_by_id_returns_org_for_member(self, api_client: TestClient) -> None:
        headers_a, org_a = member_org(api_client, "get-c@example.com", name="Get Gamma")
        response = api_client.get(f"{API}/{org_a['id']}", headers=headers_a)
        assert response.status_code == 200
        assert response.json()["id"] == org_a["id"]
        assert response.json()["role"] == "owner"


class TestUpdateOrganization:
    def test_owner_patch_updates_profile(self, api_client: TestClient) -> None:
        headers_a, org_a = member_org(api_client, "patch-a@example.com", name="Patch Alpha")
        response = api_client.patch(
            f"{API}/{org_a['id']}",
            json={"name": "Patch Alpha Renewed", "currency": "eur"},
            headers={**headers_a, "X-Organization-Id": org_a["id"]},
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Patch Alpha Renewed"
        assert response.json()["currency"] == "EUR"

    def test_patch_requires_organization_header(self, api_client: TestClient) -> None:
        headers_a, org_a = member_org(api_client, "patch-b@example.com", name="Patch Bravo")
        response = api_client.patch(f"{API}/{org_a['id']}", json={"name": "X"}, headers=headers_a)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "organization_context_required"

    def test_non_owner_patch_forbidden(self, api_client: TestClient, test_db_engine: Engine) -> None:
        _, org_a = member_org(api_client, "patch-c@example.com", name="Patch Charlie")
        viewer = register(api_client, "viewer@example.com")
        viewer_id = viewer.json()["user"]["id"]
        # Seed a second member (viewer) through the real invitation + accept path.
        with test_db_engine.connect() as connection:
            connection.execute(
                text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_a["id"]}
            )
            connection.execute(
                text(
                    "INSERT INTO invitations (organization_id, email, role, token_hash, expires_at) "
                    "VALUES (:oid, 'viewer@example.com', 'viewer', :hash, now() + interval '1 day')"
                ),
                {"oid": org_a["id"], "hash": "seed-hash-patch-c"},
            )
            connection.execute(
                text("SELECT app_accept_invitation(:hash, :uid)"),
                {"hash": "seed-hash-patch-c", "uid": viewer_id},
            )
            connection.commit()
        response = api_client.patch(
            f"{API}/{org_a['id']}",
            json={"name": "Hacked"},
            headers={**auth_headers(viewer), "X-Organization-Id": org_a["id"]},
        )
        assert response.status_code == 403

    def test_create_and_update_are_audited(
        self, api_client: TestClient, test_db_engine: Engine
    ) -> None:
        headers_a, org_a = member_org(api_client, "audit@example.com", name="Audit Co")
        response = api_client.patch(
            f"{API}/{org_a['id']}",
            json={"name": "Audit Co Updated"},
            headers={**headers_a, "X-Organization-Id": org_a["id"]},
        )
        assert response.status_code == 200
        with test_db_engine.connect() as connection:
            connection.execute(
                text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_a["id"]}
            )
            rows = connection.execute(
                text("SELECT action FROM audit_logs WHERE organization_id = :oid ORDER BY created_at"),
                {"oid": org_a["id"]},
            ).all()
            connection.rollback()
        actions = [row[0] for row in rows]
        assert "organization.created" in actions
        assert "organization.updated" in actions