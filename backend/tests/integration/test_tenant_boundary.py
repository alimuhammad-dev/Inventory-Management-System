"""Phase 2 tenant-boundary gate (tasks 2.4 verify + 2.8).

Two organizations on one real PostgreSQL instance; every cross-tenant attempt runs
as `inventoryos_app` (NOBYPASSRLS) so RLS is enforced at runtime, never as superuser.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

AUTH = "/api/v1/auth"
API = "/api/v1/organizations"


def register(client: TestClient, email: str):
    return client.post(f"{AUTH}/register", json={"email": email, "password": "GoodPass1234"})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def owner_with_org(client: TestClient, email: str, name: str):
    owner = register(client, email)
    headers = auth_headers(owner)
    response = client.post(
        API, json={"name": name, "currency": "USD", "timezone": "UTC"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return headers, response.json()


def tenant_headers(headers: dict, org: dict) -> dict:
    return {**headers, "X-Organization-Id": org["id"]}


def add_member(client: TestClient, owner_headers: dict, org: dict, email: str) -> None:
    invitation = client.post(
        f"{API}/{org['id']}/invitations",
        json={"email": email, "role": "viewer"},
        headers=tenant_headers(owner_headers, org),
    )
    assert invitation.status_code == 201, invitation.text
    member = register(client, email)
    accepted = client.post(
        "/api/v1/invitations/accept",
        json={"token": invitation.json()["token"]},
        headers=auth_headers(member),
    )
    assert accepted.status_code == 201, accepted.text


def member_count(client: TestClient, headers: dict, org: dict) -> int:
    response = client.get(f"{API}/{org['id']}/members", headers=tenant_headers(headers, org))
    assert response.status_code == 200, response.text
    return response.json()["total"]


class TestTenantIsolation:
    def test_cross_tenant_read_never_reveals_other_org(self, api_client: TestClient) -> None:
        headers_a, org_a = owner_with_org(api_client, "iso-a@example.com", "Iso Alpha")
        _headers_b, org_b = owner_with_org(api_client, "iso-b@example.com", "Iso Beta")
        # Direct lookup: 404, existence never revealed (spec §5.2.1(4)).
        assert api_client.get(f"{API}/{org_b['id']}", headers=headers_a).status_code == 404
        # Listing: only own memberships.
        listing = api_client.get(API, headers=headers_a).json()
        assert [item["id"] for item in listing] == [org_a["id"]]
        # Tenant-scoped route with a foreign org in the path: 404.
        response = api_client.get(
            f"{API}/{org_b['id']}/members", headers=tenant_headers(headers_a, org_a)
        )
        assert response.status_code == 404

    def test_cross_tenant_write_blocked_by_rls_at_runtime(
        self, api_client: TestClient, test_db_engine: Engine
    ) -> None:
        headers_a, org_a = owner_with_org(api_client, "write-a@example.com", "Write Alpha")
        _, org_b = owner_with_org(api_client, "write-b@example.com", "Write Beta")
        a_user_id = api_client.get(f"{AUTH}/me", headers=headers_a).json()["user"]["id"]
        # Inside A's tenant context, writing B's data must violate RLS WITH CHECK.
        with test_db_engine.connect() as connection:
            connection.execute(
                text("SELECT set_config('app.user_id', :uid, true)"), {"uid": a_user_id}
            )
            connection.execute(
                text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org_a["id"]}
            )
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO invitations (organization_id, email, role, token_hash, expires_at) "
                        "VALUES (:oid, 'ghost@example.com', 'viewer', 'boundary-hash', now() + interval '1 day')"
                    ),
                    {"oid": org_b["id"]},
                )
            connection.rollback()

    def test_context_does_not_leak_across_pooled_connections(self, api_client: TestClient) -> None:
        # Same client/engine for all requests: transaction-local set_config must never
        # bleed from one request into the next (design §2.1.3.1).
        headers_a, org_a = owner_with_org(api_client, "leak-a@example.com", "Leak Alpha")
        add_member(api_client, headers_a, org_a, "leak-a-plus@example.com")  # 2 members
        headers_b, org_b = owner_with_org(api_client, "leak-b@example.com", "Leak Beta")
        add_member(api_client, headers_b, org_b, "leak-b-plus@example.com")  # 2 members
        add_member(api_client, headers_b, org_b, "leak-b-plus2@example.com")  # 3 members
        assert member_count(api_client, headers_a, org_a) == 2
        assert member_count(api_client, headers_b, org_b) == 3
        assert member_count(api_client, headers_a, org_a) == 2  # still correct after B's requests
        assert member_count(api_client, headers_b, org_b) == 3

    def test_membership_replacement_takes_effect_immediately(self, api_client: TestClient) -> None:
        headers_a, org_a = owner_with_org(api_client, "kick2-owner@example.com", "Kick2 Org")
        invitation = api_client.post(
            f"{API}/{org_a['id']}/invitations",
            json={"email": "kick2-member@example.com", "role": "viewer"},
            headers=tenant_headers(headers_a, org_a),
        )
        member = register(api_client, "kick2-member@example.com")
        member_headers = auth_headers(member)
        accepted = api_client.post(
            "/api/v1/invitations/accept",
            json={"token": invitation.json()["token"]},
            headers=member_headers,
        )
        assert accepted.status_code == 201
        removed = api_client.delete(
            f"{API}/{org_a['id']}/members/{member.json()['user']['id']}",
            headers=tenant_headers(headers_a, org_a),
        )
        assert removed.status_code == 204
        # No grace period: the very next request is denied.
        response = api_client.get(
            f"{API}/{org_a['id']}/members", headers=tenant_headers(member_headers, org_a)
        )
        assert response.status_code == 403


class TestFailClosed:
    def test_missing_context_rejected(self, api_client: TestClient) -> None:
        headers_a, org_a = owner_with_org(api_client, "ctx-owner@example.com", "Ctx Org")
        response = api_client.get(f"{API}/{org_a['id']}/members", headers=headers_a)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "organization_context_required"

    def test_malformed_context_rejected(self, api_client: TestClient) -> None:
        headers_a, org_a = owner_with_org(api_client, "malformed-owner@example.com", "Malformed Org")
        response = api_client.get(
            f"{API}/{org_a['id']}/members",
            headers={**headers_a, "X-Organization-Id": "not-a-uuid"},
        )
        assert response.status_code == 400

    def test_context_for_org_without_membership_rejected(self, api_client: TestClient) -> None:
        headers_a, org_a = owner_with_org(api_client, "hijack-a@example.com", "Hijack Alpha")
        _, org_b = owner_with_org(api_client, "hijack-b@example.com", "Hijack Beta")
        # A claims B's organization: membership is verified server-side (spec §5.2.1(6)).
        response = api_client.get(
            f"{API}/{org_a['id']}/members", headers=tenant_headers(headers_a, org_b)
        )
        assert response.status_code == 403

    def test_suspended_organization_forbidden(
        self, api_client: TestClient, test_db_engine: Engine
    ) -> None:
        headers_b, org_b = owner_with_org(api_client, "suspend-owner@example.com", "Suspend Org")
        b_user_id = api_client.get(f"{AUTH}/me", headers=headers_b).json()["user"]["id"]
        with test_db_engine.connect() as connection:
            connection.execute(
                text("SELECT set_config('app.user_id', :uid, true)"), {"uid": b_user_id}
            )
            connection.execute(
                text("UPDATE organizations SET status = 'suspended' WHERE id = :oid"),
                {"oid": org_b["id"]},
            )
            connection.commit()
        response = api_client.get(
            f"{API}/{org_b['id']}/members", headers=tenant_headers(headers_b, org_b)
        )
        assert response.status_code == 403

    def test_catalog_routes_require_authentication(self, api_client: TestClient) -> None:
        # Phase 3 added catalog routes; the boundary still holds: no token -> 401,
        # no tenant context -> 400 (fail closed before any data is touched).
        assert api_client.get("/api/v1/categories").status_code == 401
        headers_a, _org_a = owner_with_org(api_client, "gate-owner@example.com", "Gate Org")
        response = api_client.get("/api/v1/categories", headers=headers_a)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "organization_context_required"