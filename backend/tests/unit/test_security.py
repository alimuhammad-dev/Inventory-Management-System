import pytest

from inventory_os.core.errors import UnauthenticatedError, ValidationError
from inventory_os.core.rate_limit import RateLimiter
from inventory_os.core.security import (
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_PATH,
    clear_auth_cookies,
    create_access_token,
    decode_access_token,
    generate_csrf_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    normalize_email,
    set_auth_cookies,
    validate_password_policy,
    verify_password,
)

SECRET = "unit-test-secret-key-0123456789abcdef"


class TestPasswordPolicy:
    def test_valid_password_passes(self) -> None:
        validate_password_policy("GoodPass1234")

    def test_too_short_rejected(self) -> None:
        with pytest.raises(ValidationError) as exc:
            validate_password_policy("Ab1")
        assert any("12 characters" in d["message"] for d in exc.value.details)

    def test_missing_uppercase_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_password_policy("lowercase1234")

    def test_missing_lowercase_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_password_policy("UPPERCASE1234")

    def test_missing_digit_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_password_policy("NoDigitsHere")


class TestPasswordHashing:
    def test_hash_and_verify_round_trip(self) -> None:
        hashed = hash_password("GoodPass1234")
        assert hashed != "GoodPass1234"
        assert verify_password(hashed, "GoodPass1234")
        assert not verify_password(hashed, "WrongPass1234")

    def test_hash_is_salted(self) -> None:
        assert hash_password("GoodPass1234") != hash_password("GoodPass1234")


class TestAccessTokens:
    def test_claims_limited_to_allowed_set(self) -> None:
        token = create_access_token("user-1", SECRET, 900)
        payload = decode_access_token(token, SECRET)
        assert set(payload) == {"sub", "type", "exp", "iat", "jti"}
        assert payload["sub"] == "user-1"
        assert payload["type"] == "access"

    def test_expired_token_rejected(self) -> None:
        token = create_access_token("user-1", SECRET, -10)
        with pytest.raises(UnauthenticatedError):
            decode_access_token(token, SECRET)

    def test_wrong_secret_rejected(self) -> None:
        token = create_access_token("user-1", SECRET, 900)
        with pytest.raises(UnauthenticatedError):
            decode_access_token(token, "other-secret-key-0123456789abc")

    def test_unique_jti(self) -> None:
        t1 = create_access_token("user-1", SECRET, 900)
        t2 = create_access_token("user-1", SECRET, 900)
        assert decode_access_token(t1, SECRET)["jti"] != decode_access_token(t2, SECRET)["jti"]


class TestEmailNormalization:
    def test_strips_and_lowercases(self) -> None:
        assert normalize_email("  User@Example.COM ") == "user@example.com"

    def test_invalid_email_rejected(self) -> None:
        with pytest.raises(ValidationError):
            normalize_email("not-an-email")


class TestRefreshTokens:
    def test_token_hash_is_sha256(self) -> None:
        token = generate_refresh_token()
        assert hash_token(token) != token
        assert len(hash_token(token)) == 64

    def test_tokens_are_unique(self) -> None:
        assert generate_refresh_token() != generate_refresh_token()


class TestCookies:
    def test_set_auth_cookies_attributes(self) -> None:
        cookies: list[tuple] = []

        class FakeResponse:
            def set_cookie(self, *args: object, **kwargs: object) -> None:
                cookies.append((args, kwargs))

        response = FakeResponse()
        set_auth_cookies(response, "refresh-value", "csrf-value")
        refresh_args, refresh_kwargs = cookies[0]
        csrf_args, csrf_kwargs = cookies[1]
        assert refresh_args[0] == "refresh_token"
        assert refresh_kwargs["httponly"] is True
        assert refresh_kwargs["secure"] is True
        assert refresh_kwargs["samesite"] == "lax"
        assert refresh_kwargs["path"] == REFRESH_COOKIE_PATH
        assert csrf_args[0] == CSRF_COOKIE_NAME
        assert csrf_kwargs["httponly"] is False

    def test_clear_auth_cookies(self) -> None:
        deleted: list[tuple] = []

        class FakeResponse:
            def delete_cookie(self, *args: object, **kwargs: object) -> None:
                deleted.append((args, kwargs))

        response = FakeResponse()
        clear_auth_cookies(response)
        assert deleted[0][0][0] == "refresh_token"
        assert deleted[1][0][0] == CSRF_COOKIE_NAME


class TestCsrf:
    def test_csrf_token_generated(self) -> None:
        assert len(generate_csrf_token()) >= 32


class TestRateLimiter:
    def test_allows_up_to_limit_then_blocks(self) -> None:
        limiter = RateLimiter(limit=3, window_seconds=60)
        results = [limiter.check("key", now=100.0)[0] for _ in range(4)]
        assert results == [True, True, True, False]

    def test_retry_after_positive_when_blocked(self) -> None:
        limiter = RateLimiter(limit=1, window_seconds=60)
        limiter.check("key", now=100.0)
        allowed, retry_after = limiter.check("key", now=101.0)
        assert not allowed
        assert retry_after >= 1

    def test_window_expires(self) -> None:
        limiter = RateLimiter(limit=1, window_seconds=10)
        assert limiter.check("key", now=100.0)[0]
        assert not limiter.check("key", now=105.0)[0]
        assert limiter.check("key", now=111.0)[0]

    def test_keys_are_independent(self) -> None:
        limiter = RateLimiter(limit=1, window_seconds=60)
        assert limiter.check("a", now=100.0)[0]
        assert limiter.check("b", now=100.0)[0]