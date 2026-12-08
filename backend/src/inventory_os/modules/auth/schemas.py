from typing import Any
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from inventory_os.config import get_settings


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class UserResponse(BaseModel):
    id: UUID
    email: str


class AuthResponse(TokenResponse):
    user: UserResponse


class MembershipResponse(BaseModel):
    organization_id: UUID
    organization_name: str
    slug: str
    role: str


class MeResponse(BaseModel):
    user: UserResponse
    memberships: list[MembershipResponse]
    is_platform_admin: bool



def auth_response(user_id: str, email: str, access_token: str) -> dict[str, Any]:
    settings = get_settings()
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_ttl_seconds,
        "user": {"id": user_id, "email": email},
    }
