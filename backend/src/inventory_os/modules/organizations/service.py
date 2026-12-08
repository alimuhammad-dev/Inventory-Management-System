"""organizations module service layer."""

import re
import secrets
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlmodel import Session

from inventory_os.config import Settings, get_settings
from inventory_os.core.audit import write_audit
from inventory_os.core.errors import ConflictError, NotFoundError, RateLimitError, ValidationError
from inventory_os.core.pagination import paginate
from inventory_os.core.rate_limit import RateLimiter
from inventory_os.core.security import hash_token, normalize_email
from inventory_os.core.tenant_context import (
    CurrentUser,
    TenantContext,
    set_tenant_context,
    set_user_context,
)

invite_limiter = RateLimiter(limit=get_settings().invitation_rate_limit_per_hour, window_seconds=3600)

# Membership-joined organization select: RLS already restricts organizations to those
# where current_app_user() has an active membership; the join carries the role.
ORG_SELECT = (
    "SELECT o.id, o.name, o.slug, o.industry, o.status, o.currency, o.timezone, "
    "o.created_at, o.updated_at, m.role "
    "FROM organizations o "
    "JOIN organization_members m ON m.organization_id = o.id AND m.user_id = :uid "
    "AND m.status = 'active' "
)


def _validate_timezone(timezone: str) -> None:
    try:
        ZoneInfo(timezone)
    except (ValueError, KeyError, ModuleNotFoundError) as exc:
        # ValueError: malformed key; KeyError (ZoneInfoNotFoundError): unknown zone;
        # ModuleNotFoundError: tzdata fallback package absent (slim images rely on system tzdata).
        raise ValidationError(
            "invalid timezone",
            details=[{"field": "timezone", "message": "must be a valid IANA timezone"}],
        ) from exc


def _derive_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")[:50].rstrip("-")
    if not base:
        raise ValidationError(
            "name must contain at least one letter or digit",
            details=[{"field": "name", "message": "must contain at least one letter or digit"}],
        )
    return base


def _row_to_dict(row: object) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "slug": row.slug,
        "industry": row.industry,
        "status": row.status,
        "currency": row.currency,
        "timezone": row.timezone,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "role": row.role,
    }


def create_organization(
    session: Session,
    user: CurrentUser,
    *,
    name: str,
    slug: str | None,
    industry: str | None,
    currency: str,
    timezone: str,
) -> dict:
    """Atomically create organization + settings + owner membership (spec §5.2.1(1))."""
    _validate_timezone(timezone)
    normalized_currency = currency.upper()

    if slug is not None:
        candidates = [slug]
        exhausted_message = "slug is already taken"
    else:
        base = _derive_slug(name)
        candidates = [base] + [f"{base}-{suffix}" for suffix in range(2, 100)]
        exhausted_message = "could not derive a unique slug"

    org_id = None
    for candidate in candidates:
        # Re-establish transaction-local RLS context: a previous failed attempt
        # rolled back, which also rolled back the set_config() calls.
        set_user_context(session, str(user.id))
        try:
            org_id = session.execute(
                text("SELECT app_create_organization(:name, :slug, :industry, :currency, :timezone, :owner)"),
                {
                    "name": name,
                    "slug": candidate,
                    "industry": industry,
                    "currency": normalized_currency,
                    "timezone": timezone,
                    "owner": str(user.id),
                },
            ).scalar_one()
            break
        except IntegrityError as exc:
            if "slug_taken" not in str(exc.orig):
                raise
            session.rollback()
    if org_id is None:
        raise ConflictError(exhausted_message)

    # The creator just became the owner; establish tenant context so the audit
    # append satisfies audit_logs RLS (organization_id = current_tenant()).
    set_tenant_context(session, str(org_id))
    write_audit(
        session,
        organization_id=str(org_id),
        actor_id=str(user.id),
        action="organization.created",
        entity_type="organization",
        entity_id=str(org_id),
        metadata={"slug": candidate, "name": name},
    )

    row = session.execute(
        text(f"{ORG_SELECT} WHERE o.id = :oid"),
        {"uid": str(user.id), "oid": str(org_id)},
    ).first()
    if row is None:  # pragma: no cover - creation succeeded in this transaction
        raise NotFoundError("organization not found")
    return _row_to_dict(row)


def list_organizations(session: Session, user: CurrentUser) -> list[dict]:
    rows = session.execute(
        text(f"{ORG_SELECT} ORDER BY o.name"),
        {"uid": str(user.id)},
    ).all()
    return [_row_to_dict(row) for row in rows]


def get_organization(session: Session, user: CurrentUser, organization_id: str) -> dict:
    row = session.execute(
        text(f"{ORG_SELECT} WHERE o.id = :oid"),
        {"uid": str(user.id), "oid": organization_id},
    ).first()
    if row is None:
        # Non-member organizations are indistinguishable from missing ones (spec §5.2.1(4)).
        raise NotFoundError("organization not found")
    return _row_to_dict(row)


def update_organization(
    session: Session,
    ctx: TenantContext,
    organization_id: str,
    *,
    name: str | None,
    industry: str | None,
    currency: str | None,
    timezone: str | None,
) -> dict:
    if organization_id != str(ctx.organization_id):
        raise NotFoundError("organization not found")

    updates: dict[str, object] = {}
    if name is not None:
        updates["name"] = name
    if industry is not None:
        updates["industry"] = industry
    if currency is not None:
        updates["currency"] = currency.upper()
    if timezone is not None:
        _validate_timezone(timezone)
        updates["timezone"] = timezone

    if updates:
        assignments = ", ".join(f"{field} = :{field}" for field in updates)
        session.execute(
            text(f"UPDATE organizations SET {assignments}, updated_at = now() WHERE id = :oid"),
            {**updates, "oid": organization_id},
        )
        write_audit(
            session,
            organization_id=organization_id,
            actor_id=str(ctx.user.id),
            action="organization.updated",
            entity_type="organization",
            entity_id=organization_id,
            metadata={"fields": sorted(updates)},
        )

    row = session.execute(
        text(f"{ORG_SELECT} WHERE o.id = :oid"),
        {"uid": str(ctx.user.id), "oid": organization_id},
    ).first()
    if row is None:  # pragma: no cover - membership verified by the context pipeline
        raise NotFoundError("organization not found")
    return _row_to_dict(row)

def _require_path_org(ctx: TenantContext, organization_id: str) -> None:
    if organization_id != str(ctx.organization_id):
        raise NotFoundError("organization not found")


def _member_view(session: Session, organization_id: str, user_id: str) -> dict:
    rows = session.execute(
        text("SELECT user_id, email, role, status, created_at FROM app_list_members(:oid)"),
        {"oid": organization_id},
    ).all()
    row = next((r for r in rows if str(r.user_id) == user_id), None)
    if row is None:
        raise NotFoundError("member not found")
    return {
        "user_id": row.user_id,
        "email": row.email,
        "role": row.role,
        "status": row.status,
        "created_at": row.created_at,
    }


def list_members(session: Session, ctx: TenantContext, organization_id: str, limit: int, offset: int) -> dict:
    _require_path_org(ctx, organization_id)
    rows = session.execute(
        text("SELECT user_id, email, role, status, created_at FROM app_list_members(:oid)"),
        {"oid": organization_id},
    ).all()
    items = [
        {
            "user_id": row.user_id,
            "email": row.email,
            "role": row.role,
            "status": row.status,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    return paginate(items[offset : offset + limit], len(items), limit, offset)


def _load_member(session: Session, organization_id: str, user_id: str):
    return session.execute(
        text(
            "SELECT user_id, role, status FROM organization_members "
            "WHERE organization_id = :oid AND user_id = :uid"
        ),
        {"oid": organization_id, "uid": user_id},
    ).first()


def _active_owner_count(session: Session, organization_id: str) -> int:
    """Count active owners, locking their rows to serialize concurrent owner demotions."""
    rows = session.execute(
        text(
            "SELECT user_id FROM organization_members "
            "WHERE organization_id = :oid AND role = 'owner' AND status = 'active' "
            "FOR UPDATE"
        ),
        {"oid": organization_id},
    ).all()
    return len(rows)


def update_member(
    session: Session, ctx: TenantContext, organization_id: str, user_id: str, role: str
) -> dict:
    _require_path_org(ctx, organization_id)
    member = _load_member(session, organization_id, user_id)
    if member is None or member.status != "active":
        raise NotFoundError("member not found")
    if member.role == "owner" and role != "owner" and _active_owner_count(session, organization_id) <= 1:
        raise ConflictError("cannot demote the last active owner")
    session.execute(
        text(
            "UPDATE organization_members SET role = :role, updated_at = now() "
            "WHERE organization_id = :oid AND user_id = :uid"
        ),
        {"role": role, "oid": organization_id, "uid": user_id},
    )
    write_audit(
        session,
        organization_id=organization_id,
        actor_id=str(ctx.user.id),
        action="member.role_changed",
        entity_type="member",
        entity_id=user_id,
        metadata={"role": role},
    )
    return _member_view(session, organization_id, user_id)


def remove_member(session: Session, ctx: TenantContext, organization_id: str, user_id: str) -> None:
    _require_path_org(ctx, organization_id)
    member = _load_member(session, organization_id, user_id)
    if member is None or member.status != "active":
        raise NotFoundError("member not found")
    if member.role == "owner" and _active_owner_count(session, organization_id) <= 1:
        raise ConflictError("cannot remove the last active owner")
    session.execute(
        text(
            "UPDATE organization_members SET status = 'removed', updated_at = now() "
            "WHERE organization_id = :oid AND user_id = :uid"
        ),
        {"oid": organization_id, "uid": user_id},
    )
    write_audit(
        session,
        organization_id=organization_id,
        actor_id=str(ctx.user.id),
        action="member.removed",
        entity_type="member",
        entity_id=user_id,
    )


def create_invitation(
    session: Session,
    ctx: TenantContext,
    settings: Settings,
    email_sender,
    organization_id: str,
    email: str,
    role: str,
) -> dict:
    _require_path_org(ctx, organization_id)
    allowed, retry_after = invite_limiter.check(f"invite:{organization_id}")
    if not allowed:
        raise RateLimitError("too many invitations", details=[{"retry_after": retry_after}])
    normalized = normalize_email(email)

    # D11: an already-active membership cannot be re-invited (inactive → reactivate on accept).
    status = session.execute(
        text("SELECT app_member_status(:oid, :email)"),
        {"oid": organization_id, "email": normalized},
    ).scalar()
    if status == "active":
        raise ConflictError("user is already an active member")

    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.invitation_ttl_seconds)
    row = session.execute(
        text(
            "INSERT INTO invitations (organization_id, email, role, token_hash, expires_at) "
            "VALUES (:oid, :email, :role, :hash, :expires) RETURNING id, created_at"
        ),
        {
            "oid": organization_id,
            "email": normalized,
            "role": role,
            "hash": hash_token(token),
            "expires": expires_at,
        },
    ).first()
    write_audit(
        session,
        organization_id=organization_id,
        actor_id=str(ctx.user.id),
        action="invitation.issued",
        entity_type="invitation",
        entity_id=str(row.id),
        metadata={"email": normalized, "role": role},
    )
    org_name = session.execute(
        text("SELECT name FROM organizations WHERE id = :oid"), {"oid": organization_id}
    ).scalar()
    email_sender.send_invitation(
        to_email=normalized,
        invitation_link=f"/invitations/accept?token={token}",
        organization_name=org_name or "",
    )
    return {
        "id": row.id,
        "email": normalized,
        "role": role,
        "expires_at": expires_at,
        "used_at": None,
        "created_at": row.created_at,
        # Development affordance so the accept flow is testable without email access.
        "token": token if settings.env == "development" else None,
    }


def list_invitations(session: Session, ctx: TenantContext, organization_id: str, limit: int, offset: int) -> dict:
    _require_path_org(ctx, organization_id)
    total = session.execute(
        text("SELECT count(*) FROM invitations WHERE organization_id = :oid"),
        {"oid": organization_id},
    ).scalar_one()
    rows = session.execute(
        text(
            "SELECT id, email, role, expires_at, used_at, created_at FROM invitations "
            "WHERE organization_id = :oid ORDER BY created_at LIMIT :limit OFFSET :offset"
        ),
        {"oid": organization_id, "limit": limit, "offset": offset},
    ).all()
    items = [
        {
            "id": row.id,
            "email": row.email,
            "role": row.role,
            "expires_at": row.expires_at,
            "used_at": row.used_at,
            "created_at": row.created_at,
            "token": None,
        }
        for row in rows
    ]
    return paginate(items, total, limit, offset)


def cancel_invitation(session: Session, ctx: TenantContext, organization_id: str, invitation_id: str) -> None:
    _require_path_org(ctx, organization_id)
    deleted = session.execute(
        text("DELETE FROM invitations WHERE id = :iid AND organization_id = :oid"),
        {"iid": invitation_id, "oid": organization_id},
    ).rowcount
    if deleted == 0:
        raise NotFoundError("invitation not found")
    write_audit(
        session,
        organization_id=organization_id,
        actor_id=str(ctx.user.id),
        action="invitation.cancelled",
        entity_type="invitation",
        entity_id=invitation_id,
    )


def accept_invitation(session: Session, user: CurrentUser, token: str) -> dict:
    """Authenticated invitee redeems a single-use invitation (spec §5.3)."""
    try:
        row = session.execute(
            text("SELECT organization_id, role FROM app_accept_invitation(:hash, :uid)"),
            {"hash": hash_token(token), "uid": str(user.id)},
        ).first()
    except DBAPIError as exc:
        message = str(exc.orig)
        if "invitation_invalid" in message:
            raise NotFoundError("invitation not found") from exc
        if "invitation_used" in message or "invitation_expired" in message:
            raise ConflictError("invitation is no longer valid") from exc
        if "membership_exists" in message:
            raise ConflictError("already an active member") from exc
        raise

    org_id = str(row.organization_id)
    # Establish tenant context for the audit append (RLS: organization_id = current_tenant()).
    set_tenant_context(session, org_id)
    write_audit(
        session,
        organization_id=org_id,
        actor_id=str(user.id),
        action="invitation.accepted",
        entity_type="invitation",
        metadata={"role": row.role},
    )
    org = session.execute(
        text("SELECT name FROM organizations WHERE id = :oid"), {"oid": org_id}
    ).first()
    membership = session.execute(
        text(
            "SELECT created_at FROM organization_members "
            "WHERE organization_id = :oid AND user_id = :uid"
        ),
        {"oid": org_id, "uid": str(user.id)},
    ).first()
    return {
        "organization_id": row.organization_id,
        "organization_name": org.name,
        "role": row.role,
        "joined_at": membership.created_at,
    }

def list_audit_logs(
    session: Session,
    ctx: TenantContext,
    *,
    actor_id: str | None,
    action: str | None,
    entity_type: str | None,
    entity_id: str | None,
    from_time: datetime | None,
    to_time: datetime | None,
    limit: int,
    offset: int,
) -> dict:
    """Tenant-scoped audit read (spec §5.12): paginated, append-only trail.

    Ordered by (created_at, id) like every other list endpoint. Actor emails
    are resolved through the SECURITY DEFINER app_list_members helper — RLS
    on users hides other members' rows from the app role. No mutation route
    exists (spec §5.12.1(3)); the runtime role holds no UPDATE/DELETE grant.
    """
    oid = str(ctx.organization_id)
    params: dict[str, object] = {"oid": oid}
    clauses = ["a.organization_id = :oid"]
    if actor_id:
        clauses.append("a.actor_id = :actor_id")
        params["actor_id"] = actor_id
    if action:
        clauses.append("a.action = :action")
        params["action"] = action
    if entity_type:
        clauses.append("a.entity_type = :entity_type")
        params["entity_type"] = entity_type
    if entity_id:
        clauses.append("a.entity_id = :entity_id")
        params["entity_id"] = entity_id
    if from_time:
        clauses.append("a.created_at >= :from_time")
        params["from_time"] = from_time
    if to_time:
        clauses.append("a.created_at <= :to_time")
        params["to_time"] = to_time
    where = " AND ".join(clauses)
    total = session.execute(
        text(f"SELECT count(*) FROM audit_logs a WHERE {where}"), params
    ).scalar_one()
    rows = session.execute(
        text(
            f"SELECT a.id, a.actor_id, m.email AS actor_email, a.action, a.entity_type, "
            f"a.entity_id, a.metadata, a.created_at "
            f"FROM audit_logs a LEFT JOIN app_list_members(:oid) m ON m.user_id = a.actor_id "
            f"WHERE {where} ORDER BY a.created_at, a.id LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    items = [
        {
            "id": row.id,
            "actor_id": row.actor_id,
            "actor_email": row.actor_email,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "metadata": row.metadata,
            "occurred_at": row.created_at,
        }
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}
