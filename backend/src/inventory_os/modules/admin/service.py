"""admin module service layer."""
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from inventory_os.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from inventory_os.core.pagination import paginate


def list_organizations(session: Session, *, status_filter: str | None, limit: int, offset: int) -> dict:
    """Platform-wide organization list via SECURITY DEFINER (design §2.2.2.12).

    organizations RLS hides non-member rows from the runtime role, so the
    list/count run definer-owned; the functions re-check the caller's
    is_platform_admin flag (fail closed).
    """
    total = session.execute(
        text("SELECT app_admin_count_organizations(:status)"),
        {"status": status_filter},
    ).scalar_one()
    rows = session.execute(
        text(
            "SELECT id, name, slug, status, member_count, created_at "
            "FROM app_admin_list_organizations(:status, :limit, :offset)"
        ),
        {"status": status_filter, "limit": limit, "offset": offset},
    ).all()
    items = [
        {
            "id": row.id,
            "name": row.name,
            "slug": row.slug,
            "status": row.status,
            "member_count": row.member_count,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    return paginate(items, total, limit, offset)


def set_organization_status(session: Session, organization_id: str, target_status: str) -> dict:
    """Suspend/reactivate an organization (design §2.2.2.12).

    The audit row is written inside the SECURITY DEFINER function: on admin
    paths the runtime role has no tenant context, so audit_logs RLS would
    reject a service-level append. The actor is resolved from the session
    user inside the function and cannot be spoofed by the caller.
    """
    try:
        result = session.execute(
            text("SELECT app_admin_set_organization_status(:oid, :status)"),
            {"oid": organization_id, "status": target_status},
        ).scalar_one()
    except DBAPIError as exc:
        message = str(exc.orig)
        if "not_platform_admin" in message:
            raise ForbiddenError("platform admin access required") from exc
        if "organization_not_found" in message:
            raise NotFoundError("organization not found", code="organization_not_found") from exc
        if "invalid_state" in message:
            raise ConflictError(
                f"organization is already {target_status}", code="invalid_state"
            ) from exc
        if "invalid_target_status" in message:
            raise ValidationError(
                "status must be active or suspended",
                details=[{"field": "status", "message": "must be active or suspended"}],
            ) from exc
        raise
    return {"status": result}
