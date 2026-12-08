"""inventory module router.

Mounted under /api/v1/inventory per the design route table (§2.2.2.6):
/inventory/levels, /inventory/movements, /inventory/adjustments,
/inventory/transfers. Reorder rules live at the top level (/reorder-rules)
and are exposed via ``reorder_router`` (registered without a prefix).
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlmodel import Session

from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.tenant_context import TenantContext, require_permission
from inventory_os.dependencies import get_db_session
from inventory_os.modules.inventory import service
from inventory_os.modules.inventory.schemas import (
    AdjustmentCreateRequest,
    AdjustmentResponse,
    InventoryLevelResponse,
    ReorderRuleCreateRequest,
    ReorderRuleResponse,
    ReorderRuleUpdateRequest,
    StockMovementResponse,
    TransferCreateRequest,
    TransferResponse,
)

router = APIRouter()
reorder_router = APIRouter()


def _ctx(permission: str):
    return Depends(require_permission(permission))


@router.post("/adjustments", response_model=AdjustmentResponse)
def post_adjustment(
    response: Response,
    payload: AdjustmentCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = _ctx("stock.adjust"),
    session: Session = Depends(get_db_session),
) -> dict:
    result = service.create_adjustment(session, ctx, payload=payload, idempotency_key=idempotency_key)
    response.status_code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
    return result.response


@router.post("/transfers", response_model=TransferResponse)
def post_transfer(
    response: Response,
    payload: TransferCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = _ctx("stock.transfer"),
    session: Session = Depends(get_db_session),
) -> dict:
    result = service.create_transfer(session, ctx, payload=payload, idempotency_key=idempotency_key)
    response.status_code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
    return result.response


@router.get("/levels", response_model=Page[InventoryLevelResponse])
def list_levels(
    warehouse_id: UUID | None = Query(default=None, alias="warehouseId"),
    product_id: UUID | None = Query(default=None, alias="productId"),
    variant_id: UUID | None = Query(default=None, alias="variantId"),
    low_stock: bool | None = Query(default=None, alias="lowStock"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("stock.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_levels(
        session,
        ctx,
        warehouse_id=str(warehouse_id) if warehouse_id else None,
        product_id=str(product_id) if product_id else None,
        variant_id=str(variant_id) if variant_id else None,
        low_stock=bool(low_stock),
        limit=resolved_limit,
        offset=resolved_offset,
    )


@router.get("/movements", response_model=Page[StockMovementResponse])
def list_movements(
    variant_id: UUID | None = Query(default=None, alias="variantId"),
    warehouse_id: UUID | None = Query(default=None, alias="warehouseId"),
    movement_type: str | None = Query(default=None, alias="type"),
    reference_type: str | None = Query(default=None, alias="referenceType"),
    reference_id: UUID | None = Query(default=None, alias="referenceId"),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("stock.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_movements(
        session,
        ctx,
        variant_id=str(variant_id) if variant_id else None,
        warehouse_id=str(warehouse_id) if warehouse_id else None,
        movement_type=movement_type,
        reference_type=reference_type,
        reference_id=str(reference_id) if reference_id else None,
        from_time=from_time,
        to_time=to_time,
        limit=resolved_limit,
        offset=resolved_offset,
    )


@reorder_router.get("/reorder-rules", response_model=Page[ReorderRuleResponse])
def list_reorder_rules(
    variant_id: UUID | None = Query(default=None, alias="variantId"),
    warehouse_id: UUID | None = Query(default=None, alias="warehouseId"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("stock.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_reorder_rules(
        session,
        ctx,
        variant_id=str(variant_id) if variant_id else None,
        warehouse_id=str(warehouse_id) if warehouse_id else None,
        limit=resolved_limit,
        offset=resolved_offset,
    )


@reorder_router.post(
    "/reorder-rules", response_model=ReorderRuleResponse, status_code=status.HTTP_201_CREATED
)
def post_reorder_rule(
    payload: ReorderRuleCreateRequest,
    ctx: TenantContext = _ctx("stock.adjust"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_reorder_rule(
        session,
        ctx,
        variant_id=str(payload.variant_id),
        warehouse_id=str(payload.warehouse_id),
        threshold=payload.threshold,
        reorder_quantity=payload.reorder_quantity,
    )


@reorder_router.patch("/reorder-rules/{rule_id}", response_model=ReorderRuleResponse)
def patch_reorder_rule(
    rule_id: UUID,
    payload: ReorderRuleUpdateRequest,
    ctx: TenantContext = _ctx("stock.adjust"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_reorder_rule(
        session,
        ctx,
        rule_id=str(rule_id),
        threshold=payload.threshold,
        reorder_quantity=payload.reorder_quantity,
    )


@reorder_router.delete("/reorder-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reorder_rule(
    rule_id: UUID,
    ctx: TenantContext = _ctx("stock.adjust"),
    session: Session = Depends(get_db_session),
) -> None:
    service.delete_reorder_rule(session, ctx, rule_id=str(rule_id))
