"""admin module schema layer."""
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class AdminOrganizationView(BaseModel):
    id: UUID
    name: str
    slug: str
    status: str
    member_count: int
    created_at: datetime


class OrganizationStatusResponse(BaseModel):
    status: str
