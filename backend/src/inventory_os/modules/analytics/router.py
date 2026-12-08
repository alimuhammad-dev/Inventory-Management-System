"""analytics module router.

Mounted under /api/v1/analytics per the design route table (§2.2.2.9):
/analytics/stock-movements and /analytics/low-stock. The dashboard summary
lives at the top level (GET /dashboard/summary) and is exposed via
``dashboard_router`` (registered without a module prefix).
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlmodel import Session

from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.tenant_context import TenantContext, require_permission
from inventory_os.dependencies import get_db_session
from inventory_os.modules.analytics import service
from inventory_os.modules.analytics.schemas import (
    DashboardSummaryResponse,
    StockMovementTrendResponse,
)
from inventory_os.modules.inventory.schemas import InventoryLevelResponse

router = APIRouter()
dashboard_router = APIRouter()


def _ctx(permission: str):
    return Depends(require_permission(permission))


@dashboard_router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    warehouse_id: UUID | None = Query(default=None, alias="warehouseId"),
    ctx: TenantContext = _ctx("analytics.view"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.dashboard_summary(
        session,
        ctx,
        from_time=from_time,
        to_time=to_time,
        warehouse_id=str(warehouse_id) if warehouse_id else None,
    )


@router.get("/stock-movements", response_model=StockMovementTrendResponse)
def get_stock_movement_trend(
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    granularity: str | None = Query(default=None),
    warehouse_id: UUID | None = Query(default=None, alias="warehouseId"),
    ctx: TenantContext = _ctx("analytics.view"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.stock_movement_trend(
        session,
        ctx,
        from_time=from_time,
        to_time=to_time,
        granularity=granularity,
        warehouse_id=str(warehouse_id) if warehouse_id else None,
    )


@router.get("/low-stock", response_model=Page[InventoryLevelResponse])
def list_low_stock(
    warehouse_id: UUID | None = Query(default=None, alias="warehouseId"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("analytics.view"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_low_stock(
        session,
        ctx,
        warehouse_id=str(warehouse_id) if warehouse_id else None,
        limit=resolved_limit,
        offset=resolved_offset,
    )
