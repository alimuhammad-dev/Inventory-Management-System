import hashlib
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from inventory_os.core.errors import UnauthenticatedError, ValidationError

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def validate_password_policy(password: str) -> None:
    details = []
    if len(password) < 12:
        details.append({"field": "password", "message": "must be at least 12 characters"})
    if not re.search(r"[A-Z]", password):
        details.append({"field": "password", "message": "must contain an uppercase letter"})
    if not re.search(r"[a-z]", password):
        details.append({"field": "password", "message": "must contain a lowercase letter"})
    if not re.search(r"\d", password):
        details.append({"field": "password", "message": "must contain a digit"})
    if details:
        raise ValidationError("password does not meet the policy", details=details)


def normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if not EMAIL_RE.match(normalized) or len(normalized) > 320:
        raise ValidationError(
            "invalid email", details=[{"field": "email", "message": "must be a valid email address"}]
        )
    return normalized


def create_access_token(user_id: str, secret_key: str, ttl_seconds: int) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "type": "access",
        "iat": now,
        "exp": now + timedelta(seconds=ttl_seconds),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, secret_key, algorithm="HS256")


def decode_access_token(token: str, secret_key: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, secret_key, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise UnauthenticatedError("token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthenticatedError("invalid token") from exc
    if payload.get("type") != "access":
        raise UnauthenticatedError("invalid token type")
    return payload


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


REFRESH_COOKIE_NAME = "refresh_token"
CSRF_COOKIE_NAME = "csrf_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def set_auth_cookies(response: Any, refresh_token: str, csrf_token: str, *, secure: bool = True) -> None:
    """Set refresh + CSRF cookies. ``secure`` must be True in production (HTTPS only)."""
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        refresh_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        path=REFRESH_COOKIE_PATH,
    )
    response.set_cookie(
        CSRF_COOKIE_NAME,
        csrf_token,
        httponly=False,
        secure=secure,
        samesite="lax",
        path="/",
    )


def clear_auth_cookies(response: Any, *, secure: bool = True) -> None:
    """Expire auth cookies; ``secure`` must match how they were set."""
    response.delete_cookie(REFRESH_COOKIE_NAME, path=REFRESH_COOKIE_PATH, secure=secure)
    response.delete_cookie(CSRF_COOKIE_NAME, path="/", secure=secure)