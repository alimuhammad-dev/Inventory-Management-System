"""organizations module schema layer."""
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"


class CreateOrganizationRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=60, pattern=SLUG_PATTERN)
    industry: str | None = Field(default=None, max_length=100)
    currency: str = Field(pattern=r"^[A-Za-z]{3}$")
    timezone: str = Field(min_length=1, max_length=64)


class UpdateOrganizationRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    industry: str | None = Field(default=None, max_length=100)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    timezone: str | None = Field(default=None, min_length=1, max_length=64)


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    industry: str | None
    status: str
    currency: str
    timezone: str
    created_at: datetime
    updated_at: datetime


class OrganizationMembershipResponse(OrganizationResponse):
    role: str

ROLE_PATTERN = r"^(owner|inventory_manager|warehouse_staff|purchasing_staff|sales_staff|viewer)$"


class MemberResponse(BaseModel):
    user_id: UUID
    email: str
    role: str
    status: str
    created_at: datetime


class UpdateMemberRequest(BaseModel):
    role: str = Field(pattern=ROLE_PATTERN)


class InvitationCreateRequest(BaseModel):
    email: EmailStr
    role: str = Field(pattern=ROLE_PATTERN)


class InvitationResponse(BaseModel):
    id: UUID
    email: str
    role: str
    expires_at: datetime
    used_at: datetime | None
    created_at: datetime
    token: str | None = None  # development only; never present in production


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=1)


class AcceptInvitationResponse(BaseModel):
    organization_id: UUID
    organization_name: str
    role: str
    joined_at: datetime

class AuditLogResponse(BaseModel):
    id: UUID
    actor_id: UUID | None
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: UUID | None
    metadata: dict[str, Any]
    occurred_at: datetime
