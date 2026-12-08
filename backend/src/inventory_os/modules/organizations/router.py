from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlmodel import Session

from inventory_os.config import Settings, get_settings
from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.ports import ConsoleEmailSender, EmailSender
from inventory_os.core.tenant_context import (
    CurrentUser,
    TenantContext,
    get_current_user,
    require_permission,
)
from inventory_os.dependencies import get_db_session
from inventory_os.modules.organizations import service
from inventory_os.modules.organizations.schemas import (
    AcceptInvitationRequest,
    AcceptInvitationResponse,
    AuditLogResponse,
    CreateOrganizationRequest,
    InvitationCreateRequest,
    InvitationResponse,
    MemberResponse,
    OrganizationMembershipResponse,
    UpdateMemberRequest,
    UpdateOrganizationRequest,
)

router = APIRouter()
accept_router = APIRouter()
audit_router = APIRouter()


def get_email_sender() -> EmailSender:
    """Dev email backend; production wiring is configured at deployment time."""
    return ConsoleEmailSender()


@router.post("", response_model=OrganizationMembershipResponse, status_code=status.HTTP_201_CREATED)
def create_organization(
    payload: CreateOrganizationRequest,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_organization(
        session,
        user,
        name=payload.name,
        slug=payload.slug,
        industry=payload.industry,
        currency=payload.currency,
        timezone=payload.timezone,
    )


@router.get("", response_model=list[OrganizationMembershipResponse])
def list_organizations(
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> list[dict]:
    return service.list_organizations(session, user)


@router.get("/{organization_id}", response_model=OrganizationMembershipResponse)
def get_organization(
    organization_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_organization(session, user, str(organization_id))


@router.patch("/{organization_id}", response_model=OrganizationMembershipResponse)
def update_organization(
    organization_id: UUID,
    payload: UpdateOrganizationRequest,
    ctx: TenantContext = Depends(require_permission("org.profile.write")),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_organization(
        session,
        ctx,
        str(organization_id),
        name=payload.name,
        industry=payload.industry,
        currency=payload.currency,
        timezone=payload.timezone,
    )


@router.get("/{organization_id}/members", response_model=Page[MemberResponse])
def list_members(
    organization_id: UUID,
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = Depends(require_permission("members.read")),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_members(session, ctx, str(organization_id), resolved_limit, resolved_offset)


@router.patch("/{organization_id}/members/{user_id}", response_model=MemberResponse)
def update_member(
    organization_id: UUID,
    user_id: UUID,
    payload: UpdateMemberRequest,
    ctx: TenantContext = Depends(require_permission("team.write")),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_member(session, ctx, str(organization_id), str(user_id), payload.role)


@router.delete("/{organization_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    organization_id: UUID,
    user_id: UUID,
    ctx: TenantContext = Depends(require_permission("team.write")),
    session: Session = Depends(get_db_session),
) -> None:
    service.remove_member(session, ctx, str(organization_id), str(user_id))


@router.post(
    "/{organization_id}/invitations",
    response_model=InvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    organization_id: UUID,
    payload: InvitationCreateRequest,
    ctx: TenantContext = Depends(require_permission("team.write")),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    email_sender: EmailSender = Depends(get_email_sender),
) -> dict:
    return service.create_invitation(
        session,
        ctx,
        settings,
        email_sender,
        str(organization_id),
        payload.email,
        payload.role,
    )


@router.get("/{organization_id}/invitations", response_model=Page[InvitationResponse])
def list_invitations(
    organization_id: UUID,
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = Depends(require_permission("team.write")),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_invitations(session, ctx, str(organization_id), resolved_limit, resolved_offset)


@router.delete(
    "/{organization_id}/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def cancel_invitation(
    organization_id: UUID,
    invitation_id: UUID,
    ctx: TenantContext = Depends(require_permission("team.write")),
    session: Session = Depends(get_db_session),
) -> None:
    service.cancel_invitation(session, ctx, str(organization_id), str(invitation_id))


@accept_router.post(
    "/invitations/accept",
    response_model=AcceptInvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
def accept_invitation(
    payload: AcceptInvitationRequest,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.accept_invitation(session, user, payload.token)

@audit_router.get("/audit-logs", response_model=Page[AuditLogResponse])
def list_audit_logs(
    actor_id: UUID | None = Query(default=None, alias="actorId"),
    action: str | None = None,
    entity_type: str | None = Query(default=None, alias="entityType"),
    entity_id: UUID | None = Query(default=None, alias="entityId"),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = Depends(require_permission("audit.read")),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_audit_logs(
        session,
        ctx,
        actor_id=str(actor_id) if actor_id else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id else None,
        from_time=from_time,
        to_time=to_time,
        limit=resolved_limit,
        offset=resolved_offset,
    )
