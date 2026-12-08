"""Pre-production review hardening (MED-1 / MED-2).

- Declared request bodies over ``settings.max_body_bytes`` are rejected with
  the standard 413 envelope before the app reads them; normal requests pass
  through untouched.
- Unhandled exceptions return the standard 500 envelope (request id kept,
  internals hidden) instead of Starlette's plain-text 500.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from inventory_os.core.errors import register_error_handlers
from inventory_os.core.logging import RequestIdMiddleware


class TestBodySizeLimit:
    def test_oversized_body_rejected_413_before_app(self, api_client: TestClient) -> None:
        # ~3 MB declared body vs the default 2 MiB limit.
        response = api_client.post(
            "/api/v1/auth/login",
            json={"email": "a" * 3_000_000, "password": "x"},
        )
        assert response.status_code == 413
        error = response.json()["error"]
        assert error["code"] == "payload_too_large"
        assert "exceeds" in error["message"]
        # The envelope keeps request-id correlation (added by the surrounding
        # RequestIdMiddleware) even on the early rejection.
        assert response.headers["x-request-id"]

    def test_normal_requests_pass_through(self, api_client: TestClient) -> None:
        # Small body still reaches the app (validation runs: 422, not 413).
        small = api_client.post("/api/v1/auth/login", json={"email": "not-an-email", "password": "x"})
        assert small.status_code == 422
        # Requests without a body are unaffected.
        live = api_client.get("/health/live")
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}


    def test_multipart_uploads_exempt_domain_gates_apply(self, api_client: TestClient) -> None:
        # Multipart bodies bypass the generic 2 MiB guard — the import module
        # enforces its own friendlier 5 MB / 5000-row gates (file_too_large).
        # Unauthenticated so the app itself answers (401), proving the request
        # was not intercepted by the middleware (which would answer 413).
        response = api_client.post(
            "/api/v1/imports/products/preview",
            files={"file": ("big.csv", b"a" * 3_000_000, "text/csv")},
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthenticated"


class TestUnhandledErrorEnvelope:
    def test_unhandled_exception_returns_envelope(self) -> None:
        app = FastAPI()
        app.add_middleware(RequestIdMiddleware)
        register_error_handlers(app)

        @app.get("/_boom")
        def boom() -> dict:
            raise RuntimeError("boom with secret details")

        # ServerErrorMiddleware re-raises after sending the response; the test
        # client must not re-raise so the envelope can be inspected.
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/_boom")
        assert response.status_code == 500
        error = response.json()["error"]
        assert error["code"] == "internal_error"
        # Internals hidden: no message, no traceback fragments.
        assert "secret" not in response.text
        assert "boom" not in response.text
        # Correlation preserved in the envelope: the id set by
        # RequestIdMiddleware before the failure is surfaced in the body (the
        # response-start header path is bypassed on this outermost layer).
        assert error["request_id"]