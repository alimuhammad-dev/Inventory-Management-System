"""purchasing module router.

Mounted directly under /api/v1 (no /purchasing prefix) per the design route
table (§2.2.2): /purchase-orders and its lifecycle + receive endpoints.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlmodel import Session

from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.tenant_context import TenantContext, require_permission
from inventory_os.dependencies import get_db_session
from inventory_os.modules.purchasing import service
from inventory_os.modules.purchasing.schemas import (
    PurchaseOrderCreateRequest,
    PurchaseOrderResponse,
    PurchaseOrderSummaryResponse,
    ReceiptResponse,
    ReceiveCreateRequest,
)

router = APIRouter()


def _ctx(permission: str):
    return Depends(require_permission(permission))


@router.post("/purchase-orders", response_model=PurchaseOrderResponse, status_code=status.HTTP_201_CREATED)
def post_purchase_order(
    payload: PurchaseOrderCreateRequest,
    ctx: TenantContext = _ctx("po.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_purchase_order(session, ctx, payload=payload)


@router.get("/purchase-orders", response_model=Page[PurchaseOrderSummaryResponse])
def list_purchase_orders(
    status_filter: str | None = Query(default=None, alias="status"),
    supplier_id: UUID | None = Query(default=None, alias="supplierId"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("orders.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_purchase_orders(
        session,
        ctx,
        status=status_filter,
        supplier_id=str(supplier_id) if supplier_id else None,
        limit=resolved_limit,
        offset=resolved_offset,
    )


@router.get("/purchase-orders/{order_id}", response_model=PurchaseOrderResponse)
def get_purchase_order(
    order_id: UUID,
    ctx: TenantContext = _ctx("orders.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_purchase_order(session, ctx, order_id=str(order_id))


@router.post("/purchase-orders/{order_id}/submit", response_model=PurchaseOrderResponse)
def submit_purchase_order(
    order_id: UUID,
    ctx: TenantContext = _ctx("po.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.submit_purchase_order(session, ctx, order_id=str(order_id))


@router.post("/purchase-orders/{order_id}/cancel", response_model=PurchaseOrderResponse)
def cancel_purchase_order(
    order_id: UUID,
    ctx: TenantContext = _ctx("po.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.cancel_purchase_order(session, ctx, order_id=str(order_id))


@router.post("/purchase-orders/{order_id}/receive", response_model=ReceiptResponse)
def receive_goods(
    response: Response,
    order_id: UUID,
    payload: ReceiveCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = _ctx("receive.post"),
    session: Session = Depends(get_db_session),
) -> dict:
    result = service.receive_goods(
        session, ctx, order_id=str(order_id), payload=payload, idempotency_key=idempotency_key
    )
    response.status_code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
    return result.response
