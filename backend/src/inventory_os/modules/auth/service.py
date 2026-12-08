import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from inventory_os.config import Settings, get_settings
from inventory_os.core.errors import (
    ConflictError,
    RateLimitError,
    UnauthenticatedError,
    ValidationError,
)
from inventory_os.core.rate_limit import RateLimiter
from inventory_os.core.security import (
    create_access_token,
    generate_csrf_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    normalize_email,
    validate_password_policy,
    verify_password,
)
from inventory_os.core.tenant_context import CurrentUser, set_user_context

_settings = get_settings()
login_limiter = RateLimiter(limit=_settings.login_rate_limit_per_minute, window_seconds=60)
register_limiter = RateLimiter(limit=_settings.register_rate_limit_per_hour, window_seconds=3600)

GENERIC_AUTH_FAILURE = "invalid credentials"


def _issue_session(
    session: Session, settings: Settings, user_id: str
) -> tuple[str, str, str]:
    """Create a new refresh family + access token. Sets user context for RLS."""
    set_user_context(session, user_id)
    refresh_token = generate_refresh_token()
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.refresh_token_ttl_seconds)
    session.execute(
        text(
            "INSERT INTO refresh_sessions (user_id, token_hash, family_id, expires_at) "
            "VALUES (:uid, :hash, :family, :expires)"
        ),
        {"uid": user_id, "hash": hash_token(refresh_token), "family": uuid.uuid4(), "expires": expires_at},
    )
    access_token = create_access_token(user_id, settings.secret_key, settings.access_token_ttl_seconds)
    return access_token, refresh_token, generate_csrf_token()


def register(
    session: Session, settings: Settings, *, email: str, password: str, client_ip: str
) -> tuple[str, str, str, str]:
    allowed, retry_after = register_limiter.check(f"register:{client_ip}")
    if not allowed:
        raise RateLimitError("too many registration attempts", details=[{"retry_after": retry_after}])

    normalized = normalize_email(email)
    validate_password_policy(password)
    hashed = hash_password(password)

    try:
        user_id = session.execute(
            text("SELECT app_register_user(:email, :hash)"), {"email": normalized, "hash": hashed}
        ).scalar_one()
    except IntegrityError as exc:
        if "email_taken" in str(exc.orig):
            raise ConflictError("email already registered") from exc
        raise

    access_token, refresh_token, csrf_token = _issue_session(session, settings, str(user_id))
    return str(user_id), access_token, refresh_token, csrf_token


def login(
    session: Session, settings: Settings, *, email: str, password: str, client_ip: str
) -> tuple[str, str, str, str]:
    try:
        normalized = normalize_email(email)
    except ValidationError as exc:
        raise UnauthenticatedError(GENERIC_AUTH_FAILURE) from exc

    allowed, retry_after = login_limiter.check(f"login:{client_ip}:{normalized}")
    if not allowed:
        raise RateLimitError("too many login attempts", details=[{"retry_after": retry_after}])

    row = session.execute(
        text("SELECT * FROM app_auth_lookup_user(:email)"), {"email": normalized}
    ).first()
    if row is None or row.status != "active" or not verify_password(row.password_hash, password):
        raise UnauthenticatedError(GENERIC_AUTH_FAILURE)

    access_token, refresh_token, csrf_token = _issue_session(session, settings, str(row.id))
    return str(row.id), access_token, refresh_token, csrf_token


def refresh(
    session: Session, settings: Settings, *, refresh_token: str
) -> tuple[str, str, str]:
    row = session.execute(
        text("SELECT * FROM app_auth_load_refresh_session(:hash)"), {"hash": hash_token(refresh_token)}
    ).first()
    if row is None:
        raise UnauthenticatedError(GENERIC_AUTH_FAILURE)
    if row.revoked_at is not None or row.expires_at < datetime.now(UTC):
        raise UnauthenticatedError(GENERIC_AUTH_FAILURE)

    set_user_context(session, str(row.user_id))

    if row.used_at is not None:
        # Replay of a used session: revoke the entire family (spec §5.1.3(4)).
        # Commit before raising: the request will end in 401, which rolls back
        # the unit of work, but the revocation must persist.
        session.execute(
            text(
                "UPDATE refresh_sessions SET revoked_at = now() "
                "WHERE family_id = :family AND revoked_at IS NULL"
            ),
            {"family": row.family_id},
        )
        session.commit()
        raise UnauthenticatedError(GENERIC_AUTH_FAILURE)

    user = session.execute(
        text("SELECT status FROM users WHERE id = :id"), {"id": str(row.user_id)}
    ).first()
    if user is None or user.status != "active":
        raise UnauthenticatedError(GENERIC_AUTH_FAILURE)

    session.execute(
        text("UPDATE refresh_sessions SET used_at = now() WHERE id = :id"), {"id": str(row.id)}
    )

    new_refresh = generate_refresh_token()
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.refresh_token_ttl_seconds)
    session.execute(
        text(
            "INSERT INTO refresh_sessions (user_id, token_hash, family_id, expires_at) "
            "VALUES (:uid, :hash, :family, :expires)"
        ),
        {
            "uid": str(row.user_id),
            "hash": hash_token(new_refresh),
            "family": row.family_id,
            "expires": expires_at,
        },
    )
    access_token = create_access_token(str(row.user_id), settings.secret_key, settings.access_token_ttl_seconds)
    return access_token, new_refresh, generate_csrf_token()


def logout(session: Session, *, refresh_token: str | None) -> None:
    if not refresh_token:
        return
    row = session.execute(
        text("SELECT * FROM app_auth_load_refresh_session(:hash)"), {"hash": hash_token(refresh_token)}
    ).first()
    if row is None:
        return
    set_user_context(session, str(row.user_id))
    session.execute(
        text("UPDATE refresh_sessions SET revoked_at = now() WHERE id = :id AND revoked_at IS NULL"),
        {"id": str(row.id)},
    )


def me(session: Session, user: CurrentUser) -> list[dict]:
    rows = session.execute(
        text(
            "SELECT m.organization_id, o.name, o.slug, m.role "
            "FROM organization_members m JOIN organizations o ON o.id = m.organization_id "
            "WHERE m.user_id = :uid AND m.status = 'active' "
            "ORDER BY o.name"
        ),
        {"uid": str(user.id)},
    ).all()
    return [
        {
            "organization_id": str(row.organization_id),
            "organization_name": row.name,
            "slug": row.slug,
            "role": row.role,
        }
        for row in rows
    ]
