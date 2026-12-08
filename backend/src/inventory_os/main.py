from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from inventory_os.config import get_settings
from inventory_os.core.body_limit import BodySizeLimitMiddleware
from inventory_os.core.db_commit import DBCommitMiddleware
from inventory_os.core.errors import register_error_handlers
from inventory_os.core.logging import RequestIdMiddleware, configure_logging
from inventory_os.database import check_database_ready, get_engine

API_V1_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()

    app = FastAPI(
        title="InventoryOS",
        version="0.1.0",
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    # Added first = innermost: the 413 envelope then flows out through
    # RequestIdMiddleware, which attaches the X-Request-Id header.
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(DBCommitMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Organization-Id", "X-CSRF-Token", "Idempotency-Key"],
        expose_headers=["X-Request-Id"],
    )

    register_error_handlers(app)

    @app.get("/health/live")
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def health_ready() -> JSONResponse:
        engine = get_engine(settings)
        if check_database_ready(engine):
            return JSONResponse({"status": "ok", "db": "up"})
        return JSONResponse({"status": "degraded", "db": "down"}, status_code=503)

    from inventory_os.modules import register_modules

    api_router = APIRouter(prefix=API_V1_PREFIX)
    register_modules(api_router)
    app.include_router(api_router)

    return app


app = create_app()