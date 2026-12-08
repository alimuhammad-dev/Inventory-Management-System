from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

AUTH = "/api/v1/auth"
API = "/api/v1/organizations"
ACCEPT = "/api/v1/invitations/accept"


def register(client: TestClient, email: str):
    return client.post(f"{AUTH}/register", json={"email": email, "password": "GoodPass1234"})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def create_org(client: TestClient, headers: dict, name: str):
    response = client.post(
        API, json={"name": name, "currency": "USD", "timezone": "UTC"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


def owner_with_org(client: TestClient, email: str, name: str):
    """Register a user, create an organization; returns (headers, org)."""
    owner = register(client, email)
    headers = auth_headers(owner)
    return headers, create_org(client, headers, name)


def tenant_headers(headers: dict, org: dict) -> dict:
    return {**headers, "X-Organization-Id": org["id"]}


def invite(client: TestClient, headers: dict, org: dict, email: str, role: str = "viewer"):
    return client.post(
        f"{API}/{org['id']}/invitations",
        json={"email": email, "role": role},
        headers=tenant_headers(headers, org),
    )


def accept(client: TestClient, headers: dict, token: str):
    return client.post(ACCEPT, json={"token": token}, headers=headers)


def add_member(
    client: TestClient,
    owner_headers: dict,
    org: dict,
    email: str,
    role: str = "viewer",
) -> tuple[dict, dict]:
    """Invite + accept for a new user; returns (member_headers, member_user_body)."""
    invitation = invite(client, owner_headers, org, email, role)
    assert invitation.status_code == 201, invitation.text
    member = register(client, email)
    member_headers = auth_headers(member)
    response = accept(client, member_headers, invitation.json()["token"])
    assert response.status_code == 201, response.text
    return member_headers, member.json()


class TestInvitationLifecycle:
    def test_issue_and_accept(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "team-owner@example.com", "Team Org One")
        invitation = invite(api_client, owner_headers, org, "newbie@example.com", "warehouse_staff")
        assert invitation.status_code == 201
        body = invitation.json()
        assert body["email"] == "newbie@example.com"
        assert body["role"] == "warehouse_staff"
        assert body["used_at"] is None
        assert body["token"]  # development affordance

        newbie = register(api_client, "newbie@example.com")
        newbie_headers = auth_headers(newbie)
        accepted = accept(api_client, newbie_headers, body["token"])
        assert accepted.status_code == 201
        assert accepted.json()["organization_id"] == org["id"]
        assert accepted.json()["role"] == "warehouse_staff"
        assert accepted.json()["organization_name"] == "Team Org One"

        # The new member can list members (members.read) and sees the owner and self.
        members = api_client.get(f"{API}/{org['id']}/members", headers=tenant_headers(newbie_headers, org))
        assert members.status_code == 200
        emails = {item["email"] for item in members.json()["items"]}
        assert emails == {"team-owner@example.com", "newbie@example.com"}

    def test_accept_reuse_returns_409(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "reuse-owner@example.com", "Reuse Org")
        invitation = invite(api_client, owner_headers, org, "reuse-member@example.com")
        member = register(api_client, "reuse-member@example.com")
        member_headers = auth_headers(member)
        token = invitation.json()["token"]
        assert accept(api_client, member_headers, token).status_code == 201
        assert accept(api_client, member_headers, token).status_code == 409

    def test_expired_invitation_returns_409(
        self, api_client: TestClient, test_db_engine: Engine
    ) -> None:
        owner_headers, org = owner_with_org(api_client, "expire-owner@example.com", "Expire Org")
        invitation = invite(api_client, owner_headers, org, "expire-member@example.com")
        member = register(api_client, "expire-member@example.com")
        with test_db_engine.connect() as connection:
            connection.execute(
                text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": org["id"]}
            )
            connection.execute(
                text("UPDATE invitations SET expires_at = now() - interval '1 hour' WHERE email = :email"),
                {"email": "expire-member@example.com"},
            )
            connection.commit()
        response = accept(api_client, auth_headers(member), invitation.json()["token"])
        assert response.status_code == 409

    def test_unknown_token_returns_404(self, api_client: TestClient) -> None:
        user = register(api_client, "unknown-token@example.com")
        response = accept(api_client, auth_headers(user), "no-such-token")
        assert response.status_code == 404

    def test_accept_requires_authentication(self, api_client: TestClient) -> None:
        response = api_client.post(ACCEPT, json={"token": "anything"})
        assert response.status_code == 401

    def test_cancel_invitation(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "cancel-owner@example.com", "Cancel Org")
        invitation = invite(api_client, owner_headers, org, "cancelled@example.com")
        invitation_id = invitation.json()["id"]
        response = api_client.delete(
            f"{API}/{org['id']}/invitations/{invitation_id}",
            headers=tenant_headers(owner_headers, org),
        )
        assert response.status_code == 204
        # The cancelled token can no longer be accepted.
        member = register(api_client, "cancelled@example.com")
        response = accept(api_client, auth_headers(member), invitation.json()["token"])
        assert response.status_code == 404
        listing = api_client.get(
            f"{API}/{org['id']}/invitations", headers=tenant_headers(owner_headers, org)
        )
        assert listing.json()["total"] == 0

    def test_invitation_rate_limited(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "ratelimit-owner@example.com", "Rate Org")
        last = None
        for i in range(21):
            last = invite(api_client, owner_headers, org, f"rl-{i}@example.com")
        assert last.status_code == 429
        assert last.json()["error"]["code"] == "rate_limited"


class TestMembershipPolicy:
    def test_invite_active_member_returns_409(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "dup-owner@example.com", "Dup Org")
        add_member(api_client, owner_headers, org, "dup-member@example.com")
        response = invite(api_client, owner_headers, org, "dup-member@example.com")
        assert response.status_code == 409

    def test_reactivate_removed_member_with_invited_role(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "react-owner@example.com", "React Org")
        member_headers, member = add_member(
            api_client, owner_headers, org, "react-member@example.com", "viewer"
        )
        removal = api_client.delete(
            f"{API}/{org['id']}/members/{member['user']['id']}",
            headers=tenant_headers(owner_headers, org),
        )
        assert removal.status_code == 204

        # D11: re-invite of an inactive membership reactivates with the invited role.
        invitation = invite(api_client, owner_headers, org, "react-member@example.com", "sales_staff")
        assert invitation.status_code == 201
        accepted = accept(api_client, member_headers, invitation.json()["token"])
        assert accepted.status_code == 201
        assert accepted.json()["role"] == "sales_staff"

    def test_removed_member_loses_access(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "kick-owner@example.com", "Kick Org")
        member_headers, member = add_member(api_client, owner_headers, org, "kicked@example.com")
        removal = api_client.delete(
            f"{API}/{org['id']}/members/{member['user']['id']}",
            headers=tenant_headers(owner_headers, org),
        )
        assert removal.status_code == 204
        response = api_client.get(
            f"{API}/{org['id']}/members", headers=tenant_headers(member_headers, org)
        )
        assert response.status_code == 403

    def test_last_owner_protection(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "last-owner@example.com", "Last Org")
        owner_id = api_client.get(f"{AUTH}/me", headers=owner_headers).json()["user"]["id"]
        demote = api_client.patch(
            f"{API}/{org['id']}/members/{owner_id}",
            json={"role": "viewer"},
            headers=tenant_headers(owner_headers, org),
        )
        assert demote.status_code == 409
        remove = api_client.delete(
            f"{API}/{org['id']}/members/{owner_id}",
            headers=tenant_headers(owner_headers, org),
        )
        assert remove.status_code == 409

    def test_role_change_takes_effect_on_next_request(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "role-owner@example.com", "Role Org")
        member_headers, member = add_member(
            api_client, owner_headers, org, "role-member@example.com", "inventory_manager"
        )
        # inventory_manager lacks team.write.
        denied = invite(api_client, member_headers, org, "someone@example.com")
        assert denied.status_code == 403
        promotion = api_client.patch(
            f"{API}/{org['id']}/members/{member['user']['id']}",
            json={"role": "owner"},
            headers=tenant_headers(owner_headers, org),
        )
        assert promotion.status_code == 200
        assert promotion.json()["role"] == "owner"
        allowed = invite(api_client, member_headers, org, "promoted-can-invite@example.com")
        assert allowed.status_code == 201

    def test_custom_role_rejected(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "custom-owner@example.com", "Custom Org")
        response = invite(api_client, owner_headers, org, "custom@example.com", role="superadmin")
        assert response.status_code == 422
        _member_headers, member = add_member(api_client, owner_headers, org, "custom-member@example.com")
        response = api_client.patch(
            f"{API}/{org['id']}/members/{member['user']['id']}",
            json={"role": "chief"},
            headers=tenant_headers(owner_headers, org),
        )
        assert response.status_code == 422

    def test_non_owner_team_management_forbidden(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "guard-owner@example.com", "Guard Org")
        member_headers, member = add_member(api_client, owner_headers, org, "guard-member@example.com")
        guarded = tenant_headers(member_headers, org)
        assert invite(api_client, member_headers, org, "x@example.com").status_code == 403
        response = api_client.patch(
            f"{API}/{org['id']}/members/{member['user']['id']}",
            json={"role": "owner"},
            headers=guarded,
        )
        assert response.status_code == 403
        response = api_client.delete(
            f"{API}/{org['id']}/members/{member['user']['id']}", headers=guarded
        )
        assert response.status_code == 403

    def test_members_list_paginated(self, api_client: TestClient) -> None:
        owner_headers, org = owner_with_org(api_client, "page-owner@example.com", "Page Org")
        add_member(api_client, owner_headers, org, "page-a@example.com")
        add_member(api_client, owner_headers, org, "page-b@example.com")
        page = api_client.get(
            f"{API}/{org['id']}/members",
            params={"limit": 2, "offset": 0},
            headers=tenant_headers(owner_headers, org),
        )
        assert page.status_code == 200
        body = page.json()
        assert body["total"] == 3
        assert len(body["items"]) == 2
        next_page = api_client.get(
            f"{API}/{org['id']}/members",
            params={"limit": 2, "offset": 2},
            headers=tenant_headers(owner_headers, org),
        )
        assert len(next_page.json()["items"]) == 1