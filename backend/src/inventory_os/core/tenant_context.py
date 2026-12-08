from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import text
from sqlmodel import Session

from inventory_os.config import Settings, get_settings
from inventory_os.core.errors import (
    ForbiddenError,
    OrganizationContextRequiredError,
    UnauthenticatedError,
)
from inventory_os.core.permissions import has_permission
from inventory_os.core.security import decode_access_token
from inventory_os.dependencies import get_db_session


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    email: str
    is_platform_admin: bool


@dataclass(frozen=True)
class TenantContext:
    user: CurrentUser
    organization_id: UUID
    role: str


def set_user_context(session: Session, user_id: str) -> None:
    session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": user_id})


def set_tenant_context(session: Session, organization_id: str) -> None:
    session.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": organization_id})


def get_current_user(
    request: Request,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> CurrentUser:
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        raise UnauthenticatedError("authentication required")
    payload = decode_access_token(auth[7:], settings.secret_key)
    user_id = payload["sub"]

    set_user_context(session, user_id)
    row = session.execute(
        text("SELECT id, email, status, is_platform_admin FROM users WHERE id = :id"),
        {"id": user_id},
    ).first()
    if row is None or row.status != "active":

        raise UnauthenticatedError("invalid credentials")
    return CurrentUser(id=row.id, email=row.email, is_platform_admin=row.is_platform_admin)


def get_tenant_context(
    request: Request,
    session: Session = Depends(get_db_session),
    user: CurrentUser = Depends(get_current_user),
) -> TenantContext:
    header = request.headers.get("x-organization-id", "")
    if not header:
        raise OrganizationContextRequiredError("X-Organization-Id header is required")
    try:
        organization_id = UUID(header)
    except ValueError as exc:
        raise OrganizationContextRequiredError("X-Organization-Id must be a UUID") from exc

    row = session.execute(
        text(
            "SELECT m.role, o.status FROM organization_members m "
            "JOIN organizations o ON o.id = m.organization_id "
            "WHERE m.organization_id = :oid AND m.user_id = :uid AND m.status = 'active'"
        ),
        {"oid": str(organization_id), "uid": str(user.id)},
    ).first()
    if row is None:
        raise ForbiddenError("organization access denied")
    if row.status != "active":
        raise ForbiddenError("organization is suspended")

    set_tenant_context(session, str(organization_id))
    return TenantContext(user=user, organization_id=organization_id, role=row.role)


def require_permission(permission: str):
    def dependency(ctx: TenantContext = Depends(get_tenant_context)) -> TenantContext:
        if not has_permission(ctx.role, permission):
            raise ForbiddenError("insufficient permissions")
        return ctx

    return dependency

def require_platform_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Separate explicit authorization for platform-admin routes (design §2.2.2.12).

    The platform-admin flag is user-scoped, never role-scoped: tenant-role
    credentials are always rejected and no organization context is involved
    on these paths.
    """
    if not user.is_platform_admin:
        raise ForbiddenError("platform admin access required")
    return user