"""Reject requests whose declared body exceeds ``settings.max_body_bytes``.

Pre-production review (MED-2): the setting existed but was never enforced.
Pure-ASGI so it rejects oversized requests before the app reads the body;
clients receive the standard error envelope (413 ``payload_too_large``)
with the request id attached by the surrounding RequestIdMiddleware.

Multipart uploads are exempt: they are gated per-endpoint with friendlier
domain errors (the CSV import enforces its own 5 MB / 5000-row limits and
reports ``file_too_large``). Chunked requests without a declared
Content-Length pass through — the limit guards the declared size, matching
the setting's intent.
"""

from typing import Any

from starlette.status import HTTP_413_REQUEST_ENTITY_TOO_LARGE

from inventory_os.config import get_settings
from inventory_os.core.errors import error_response
from inventory_os.core.logging import get_request_id


class BodySizeLimitMiddleware:
    def __init__(self, app: Any):
        self.app = app
        self.max_bytes = get_settings().max_body_bytes

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        multipart = False
        content_length = 0
        for name, value in scope.get("headers") or []:
            if name == b"content-type" and value.startswith(b"multipart/"):
                multipart = True
            if name == b"content-length":
                try:
                    content_length = int(value)
                except ValueError:
                    content_length = 0
        if not multipart and content_length > self.max_bytes:
            response = error_response(
                HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                "payload_too_large",
                f"request body of {content_length} bytes exceeds the {self.max_bytes}-byte limit",
                get_request_id(),
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)