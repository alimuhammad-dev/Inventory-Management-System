from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlmodel import Session

from inventory_os.core.errors import ValidationError
from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.tenant_context import CurrentUser, require_platform_admin
from inventory_os.dependencies import get_db_session
from inventory_os.modules.admin import service
from inventory_os.modules.admin.schemas import AdminOrganizationView, OrganizationStatusResponse

router = APIRouter()


@router.get("/organizations", response_model=Page[AdminOrganizationView])
def list_organizations(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = None,
    offset: int | None = None,
    user: CurrentUser = Depends(require_platform_admin),
    session: Session = Depends(get_db_session),
) -> dict:
    if status_filter is not None and status_filter not in ("active", "suspended"):
        raise ValidationError(
            "status must be active or suspended",
            details=[{"field": "status", "message": "must be active or suspended"}],
        )
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_organizations(
        session, status_filter=status_filter, limit=resolved_limit, offset=resolved_offset
    )


@router.post("/organizations/{organization_id}/suspend", response_model=OrganizationStatusResponse)
def suspend_organization(
    organization_id: UUID,
    user: CurrentUser = Depends(require_platform_admin),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.set_organization_status(session, str(organization_id), "suspended")


@router.post("/organizations/{organization_id}/reactivate", response_model=OrganizationStatusResponse)
def reactivate_organization(
    organization_id: UUID,
    user: CurrentUser = Depends(require_platform_admin),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.set_organization_status(session, str(organization_id), "active")
