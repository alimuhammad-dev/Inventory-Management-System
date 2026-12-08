from fastapi import APIRouter, Depends, Request, Response, status
from sqlmodel import Session

from inventory_os.config import Settings, get_settings
from inventory_os.core.errors import ForbiddenError, UnauthenticatedError
from inventory_os.core.security import CSRF_COOKIE_NAME, clear_auth_cookies, set_auth_cookies
from inventory_os.core.tenant_context import CurrentUser, get_current_user
from inventory_os.dependencies import get_db_session
from inventory_os.modules.auth import service
from inventory_os.modules.auth.schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    RegisterRequest,
    TokenResponse,
    auth_response,
)

router = APIRouter()


def verify_csrf(request: Request, settings: Settings = Depends(get_settings)) -> None:
    """Double-submit CSRF check + Origin allowlist for cookie-authenticated mutations."""
    cookie = request.cookies.get(CSRF_COOKIE_NAME)
    header = request.headers.get("x-csrf-token")
    if not cookie or not header or cookie != header:
        raise UnauthenticatedError("csrf validation failed")
    origin = request.headers.get("origin")
    if origin and origin not in settings.cors_origin_list:
        raise ForbiddenError("origin not allowed")


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    user_id, access_token, refresh_token, csrf_token = service.register(
        session, settings, email=payload.email, password=payload.password, client_ip=client_ip
    )
    set_auth_cookies(response, refresh_token, csrf_token, secure=settings.cookie_secure)
    return auth_response(user_id, payload.email.strip().lower(), access_token)


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    user_id, access_token, refresh_token, csrf_token = service.login(
        session, settings, email=payload.email, password=payload.password, client_ip=client_ip
    )
    set_auth_cookies(response, refresh_token, csrf_token, secure=settings.cookie_secure)
    return auth_response(user_id, payload.email.strip().lower(), access_token)


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    request: Request,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict:
    verify_csrf(request, settings)
    cookie_token = request.cookies.get("refresh_token")
    if not cookie_token:
        raise UnauthenticatedError("invalid credentials")
    access_token, new_refresh, csrf_token = service.refresh(session, settings, refresh_token=cookie_token)
    set_auth_cookies(response, new_refresh, csrf_token, secure=settings.cookie_secure)
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_ttl_seconds,
    }


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> None:
    verify_csrf(request, settings)
    service.logout(session, refresh_token=request.cookies.get("refresh_token"))
    clear_auth_cookies(response, secure=settings.cookie_secure)


@router.get("/me", response_model=MeResponse)
def me(
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> dict:
    memberships = service.me(session, user)
    return {
        "user": {"id": user.id, "email": user.email},
        "memberships": memberships,
        "is_platform_admin": user.is_platform_admin,
    }
