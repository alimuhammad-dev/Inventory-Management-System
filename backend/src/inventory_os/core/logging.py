import logging
import re
import uuid
from contextvars import ContextVar
from typing import Any

from fastapi import Request

_request_id_var: ContextVar[str] = ContextVar("request_id", default="")

SENSITIVE_KEYS = re.compile(r"(password|token|secret|authorization|cookie)", re.IGNORECASE)

logger = logging.getLogger("inventory_os")


def new_request_id() -> str:
    return uuid.uuid4().hex


def get_request_id(request: Request | None = None) -> str:
    if request is not None and hasattr(request.state, "request_id"):
        return request.state.request_id
    return _request_id_var.get()


class SanitizingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = SENSITIVE_KEYS.sub("[redacted]", record.msg)
        if record.args:
            record.args = tuple(
                SENSITIVE_KEYS.sub("[redacted]", arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    handler.addFilter(SanitizingFilter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


class RequestIdMiddleware:
    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            request_id = new_request_id()
            _request_id_var.set(request_id)

            async def send_with_request_id(message: dict) -> None:
                if message["type"] == "http.response.start":
                    headers = message.setdefault("headers", [])
                    headers.append((b"x-request-id", request_id.encode()))
                await send(message)

            await self.app(scope, receive, send_with_request_id)
        else:
            await self.app(scope, receive, send)