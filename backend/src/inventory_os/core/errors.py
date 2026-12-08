import logging
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.status import (
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
    HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_429_TOO_MANY_REQUESTS,
    HTTP_500_INTERNAL_SERVER_ERROR,
    HTTP_503_SERVICE_UNAVAILABLE,
)


class ApiError(Exception):
    status_code = HTTP_500_INTERNAL_SERVER_ERROR
    code = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        details: list[dict[str, Any]] | None = None,
        code: str | None = None,
    ):
        self.message = message
        self.details = details or []
        if code is not None:
            self.code = code  # instance-level override of the class default
        super().__init__(message)


class UnauthenticatedError(ApiError):
    status_code = HTTP_401_UNAUTHORIZED
    code = "unauthenticated"


class ForbiddenError(ApiError):
    status_code = HTTP_403_FORBIDDEN
    code = "forbidden"


class NotFoundError(ApiError):
    status_code = HTTP_404_NOT_FOUND
    code = "not_found"


class ConflictError(ApiError):
    status_code = HTTP_409_CONFLICT
    code = "conflict"


class ValidationError(ApiError):
    status_code = HTTP_422_UNPROCESSABLE_ENTITY
    code = "invalid_input"


class RateLimitError(ApiError):
    status_code = HTTP_429_TOO_MANY_REQUESTS
    code = "rate_limited"


class PayloadTooLargeError(ApiError):
    status_code = HTTP_413_REQUEST_ENTITY_TOO_LARGE
    code = "payload_too_large"


class ServiceUnavailableError(ApiError):
    status_code = HTTP_503_SERVICE_UNAVAILABLE
    code = "service_unavailable"


class OrganizationContextRequiredError(ApiError):
    status_code = HTTP_400_BAD_REQUEST
    code = "organization_context_required"


def error_response(
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    details: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "request_id": request_id, "details": details or []}},
    )


def register_error_handlers(app: Any) -> None:
    from inventory_os.core.logging import get_request_id

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc.status_code, exc.code, exc.message, get_request_id(request), exc.details)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(str(part) for part in error["loc"][1:]), "message": error["msg"]}
            for error in exc.errors()
        ]
        return error_response(
            HTTP_422_UNPROCESSABLE_ENTITY, "invalid_input", "Request validation failed", get_request_id(request), details
        )
    # Pre-production review (MED-1): unhandled exceptions previously fell through
    # to Starlette's plain-text 500, bypassing the error envelope and request-id
    # correlation. The envelope hides internals from the client; the traceback
    # still reaches the server log for diagnosis.
    logger = logging.getLogger("inventory_os")

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return error_response(
            HTTP_500_INTERNAL_SERVER_ERROR,
            "internal_error",
            "internal server error",
            get_request_id(request),
        )