from fastapi.testclient import TestClient

API = "/api/v1/auth"


def register(client: TestClient, email: str, password: str = "GoodPass1234"):
    return client.post(f"{API}/register", json={"email": email, "password": password})


def login(client: TestClient, email: str, password: str):
    return client.post(f"{API}/login", json={"email": email, "password": password})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


class TestRegister:
    def test_register_returns_token_and_sets_cookies(self, api_client: TestClient) -> None:
        response = register(api_client, "alice@example.com")
        assert response.status_code == 201
        body = response.json()
        assert body["user"]["email"] == "alice@example.com"
        assert body["token_type"] == "bearer"
        assert "refresh_token" in response.cookies
        assert "csrf_token" in response.cookies

    def test_duplicate_email_conflict(self, api_client: TestClient) -> None:
        register(api_client, "dup@example.com")
        response = register(api_client, "dup@example.com")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "conflict"

    def test_weak_password_rejected_with_field_detail(self, api_client: TestClient) -> None:
        response = register(api_client, "weak@example.com", "short")
        assert response.status_code == 422
        details = response.json()["error"]["details"]
        assert any(d["field"] == "password" for d in details)

    def test_invalid_email_rejected(self, api_client: TestClient) -> None:
        response = register(api_client, "not-an-email")
        assert response.status_code == 422


class TestLogin:
    def test_login_success(self, api_client: TestClient) -> None:
        register(api_client, "login@example.com")
        response = login(api_client, "login@example.com", "GoodPass1234")
        assert response.status_code == 200
        assert response.json()["user"]["email"] == "login@example.com"

    def test_unknown_email_and_wrong_password_identical_401(self, api_client: TestClient) -> None:
        register(api_client, "opacity@example.com")
        unknown = login(api_client, "ghost@example.com", "GoodPass1234")
        wrong = login(api_client, "opacity@example.com", "WrongPass1234")
        assert unknown.status_code == wrong.status_code == 401
        assert unknown.json()["error"]["message"] == wrong.json()["error"]["message"]

    def test_login_rate_limited(self, api_client: TestClient) -> None:
        for _ in range(10):
            login(api_client, "ratelimit@example.com", "WrongPass1234")
        response = login(api_client, "ratelimit@example.com", "WrongPass1234")
        assert response.status_code == 429
        assert response.json()["error"]["code"] == "rate_limited"


class TestMe:
    def test_me_returns_profile_and_memberships(self, api_client: TestClient) -> None:
        response = register(api_client, "me@example.com")
        me = api_client.get(f"{API}/me", headers=auth_headers(response))
        assert me.status_code == 200
        body = me.json()
        assert body["user"]["email"] == "me@example.com"
        assert body["memberships"] == []
        assert body["is_platform_admin"] is False

    def test_me_requires_authentication(self, api_client: TestClient) -> None:
        response = api_client.get(f"{API}/me")
        assert response.status_code == 401


class TestRefresh:
    def test_refresh_rotation(self, api_client: TestClient) -> None:
        register(api_client, "refresh@example.com")
        login(api_client, "refresh@example.com", "GoodPass1234")
        csrf = api_client.cookies["csrf_token"]
        response = api_client.post(
            f"{API}/refresh", headers={"X-CSRF-Token": csrf}
        )
        assert response.status_code == 200
        assert response.json()["access_token"]

    def test_refresh_replay_revokes_family(self, api_client: TestClient) -> None:
        register(api_client, "replay@example.com")
        login(api_client, "replay@example.com", "GoodPass1234")
        consumed_refresh = api_client.cookies["refresh_token"]
        csrf = api_client.cookies["csrf_token"]
        first = api_client.post(f"{API}/refresh", headers={"X-CSRF-Token": csrf})
        assert first.status_code == 200
        # Replay the already-consumed token: the whole family must be revoked.
        rotated_csrf = api_client.cookies["csrf_token"]
        replay = api_client.post(
            f"{API}/refresh",
            headers={
                "X-CSRF-Token": rotated_csrf,
                "Cookie": f"refresh_token={consumed_refresh}; csrf_token={rotated_csrf}",
            },
        )
        assert replay.status_code == 401
        # The rotated successor must be dead too: revocation is family-wide.
        successor = api_client.post(f"{API}/refresh", headers={"X-CSRF-Token": rotated_csrf})
        assert successor.status_code == 401

    def test_refresh_requires_csrf(self, api_client: TestClient) -> None:
        register(api_client, "nocsrf@example.com")
        login(api_client, "nocsrf@example.com", "GoodPass1234")
        response = api_client.post(f"{API}/refresh")
        assert response.status_code == 401

    def test_refresh_without_cookie(self, api_client: TestClient) -> None:
        register(api_client, "nocookie@example.com")
        response = api_client.post(f"{API}/refresh", headers={"X-CSRF-Token": "anything"})
        assert response.status_code == 401


class TestLogout:
    def test_logout_invalidates_session(self, api_client: TestClient) -> None:
        register(api_client, "logout@example.com")
        login(api_client, "logout@example.com", "GoodPass1234")
        refresh_cookie = api_client.cookies["refresh_token"]
        csrf = api_client.cookies["csrf_token"]
        logout = api_client.post(f"{API}/logout", headers={"X-CSRF-Token": csrf})
        assert logout.status_code == 204
        # A client that ignores cookie clearing must still be unable to refresh.
        refresh = api_client.post(
            f"{API}/refresh",
            headers={"X-CSRF-Token": csrf, "Cookie": f"refresh_token={refresh_cookie}; csrf_token={csrf}"},
        )
        assert refresh.status_code == 401