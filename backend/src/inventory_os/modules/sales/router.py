"""sales module router.

Mounted directly under /api/v1 (no /sales prefix) per the design route
table (§2.2.2): /sales-orders and its lifecycle + fulfill endpoints.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlmodel import Session

from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.tenant_context import TenantContext, require_permission
from inventory_os.dependencies import get_db_session
from inventory_os.modules.sales import service
from inventory_os.modules.sales.schemas import (
    FulfillCreateRequest,
    FulfillmentResponse,
    SalesOrderCreateRequest,
    SalesOrderResponse,
    SalesOrderSummaryResponse,
)

router = APIRouter()


def _ctx(permission: str):
    return Depends(require_permission(permission))


@router.post("/sales-orders", response_model=SalesOrderResponse, status_code=status.HTTP_201_CREATED)
def post_sales_order(
    payload: SalesOrderCreateRequest,
    ctx: TenantContext = _ctx("so.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_sales_order(session, ctx, payload=payload)


@router.get("/sales-orders", response_model=Page[SalesOrderSummaryResponse])
def list_sales_orders(
    status_filter: str | None = Query(default=None, alias="status"),
    customer_id: UUID | None = Query(default=None, alias="customerId"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("orders.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_sales_orders(
        session,
        ctx,
        status=status_filter,
        customer_id=str(customer_id) if customer_id else None,
        limit=resolved_limit,
        offset=resolved_offset,
    )


@router.get("/sales-orders/{order_id}", response_model=SalesOrderResponse)
def get_sales_order(
    order_id: UUID,
    ctx: TenantContext = _ctx("orders.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_sales_order(session, ctx, order_id=str(order_id))


@router.post("/sales-orders/{order_id}/confirm", response_model=SalesOrderResponse)
def confirm_sales_order(
    order_id: UUID,
    ctx: TenantContext = _ctx("so.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.confirm_sales_order(session, ctx, order_id=str(order_id))


@router.post("/sales-orders/{order_id}/cancel", response_model=SalesOrderResponse)
def cancel_sales_order(
    order_id: UUID,
    ctx: TenantContext = _ctx("so.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.cancel_sales_order(session, ctx, order_id=str(order_id))


@router.post("/sales-orders/{order_id}/fulfill", response_model=FulfillmentResponse)
def fulfill_order(
    response: Response,
    order_id: UUID,
    payload: FulfillCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = _ctx("fulfill.post"),
    session: Session = Depends(get_db_session),
) -> dict:
    result = service.fulfill_order(
        session, ctx, order_id=str(order_id), payload=payload, idempotency_key=idempotency_key
    )
    response.status_code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
    return result.response
