"""purchasing module service layer.

Purchase order lifecycle per the state machine in design §2.1.3.3 / spec
§5.8.1(3): create -> draft (NO stock change), submit, cancel (only from
draft/submitted, never once a receipt exists). Receipt posting is the only
stock increase: it runs through the inventory StockService primitive
(scope="receipt") so idempotency, deterministic locking, non-negative
validation, and movement append are structural (design G8).

Over-receipt is rejected with the outstanding detail per line (409
``over_receipt``); the whole receipt is atomic — either every line posts or
none does (the primitive's savepoint rolls back the claim too, so a failed
receipt records nothing).
"""
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from inventory_os.core.audit import write_audit
from inventory_os.core.errors import ConflictError, NotFoundError, ValidationError
from inventory_os.core.tenant_context import TenantContext
from inventory_os.modules.inventory.service import (
    ApplyResult,
    MovementSpec,
    require_idempotency_key,
    stock_service,
)
from inventory_os.modules.purchasing.schemas import (
    PurchaseOrderCreateRequest,
    ReceiveCreateRequest,
)

RECEIVABLE_STATUSES = ("submitted", "partially_received")
CANCELLABLE_STATUSES = ("draft", "submitted")
QUANTUM = Decimal("0.000001")


def _require_supplier(session: Session, oid: str, supplier_id: str) -> str:
    row = session.execute(
        text("SELECT id, name FROM suppliers WHERE organization_id = :oid AND id = :sid"),
        {"oid": oid, "sid": supplier_id},
    ).first()
    if row is None:
        raise NotFoundError("supplier not found")
    return str(row.name)


def _require_variant(session: Session, oid: str, variant_id: str, cache: dict[str, None]) -> None:
    if variant_id in cache:
        return
    row = session.execute(
        text("SELECT id FROM product_variants WHERE organization_id = :oid AND id = :vid"),
        {"oid": oid, "vid": variant_id},
    ).first()
    if row is None:
        raise NotFoundError("variant not found")
    cache[variant_id] = None


def _require_active_warehouse(session: Session, oid: str, warehouse_id: str) -> None:
    row = session.execute(
        text("SELECT id, status FROM warehouses WHERE organization_id = :oid AND id = :wid"),
        {"oid": oid, "wid": warehouse_id},
    ).first()
    if row is None:
        raise NotFoundError("warehouse not found")
    if row.status != "active":
        raise ValidationError(
            "warehouse is archived",
            code="warehouse_inactive",
            details=[{"field": "warehouse_id", "message": f"warehouse {warehouse_id} is not active"}],
        )


def _load_order(session: Session, oid: str, order_id: str) -> Any:
    row = session.execute(
        text(
            "SELECT o.id, o.supplier_id, s.name AS supplier_name, o.status, o.currency, "
            "o.reference, o.created_at, o.updated_at "
            "FROM purchase_orders o "
            "JOIN suppliers s ON s.id = o.supplier_id AND s.organization_id = o.organization_id "
            "WHERE o.organization_id = :oid AND o.id = :order_id"
        ),
        {"oid": oid, "order_id": order_id},
    ).first()
    if row is None:
        raise NotFoundError("purchase order not found")
    return row


def _load_lines(session: Session, oid: str, order_id: str) -> list[Any]:
    return session.execute(
        text(
            "SELECT i.id, i.variant_id, v.sku, i.ordered_quantity, i.unit_cost, i.received_quantity "
            "FROM purchase_order_items i "
            "JOIN product_variants v ON v.id = i.variant_id AND v.organization_id = i.organization_id "
            "WHERE i.organization_id = :oid AND i.order_id = :order_id ORDER BY i.created_at, i.id"
        ),
        {"oid": oid, "order_id": order_id},
    ).all()


def _line_view(row: Any) -> dict[str, Any]:
    outstanding = row.ordered_quantity - row.received_quantity
    return {
        "id": row.id,
        "variant_id": row.variant_id,
        "sku": row.sku,
        "ordered_quantity": row.ordered_quantity,
        "unit_cost": row.unit_cost,
        "received_quantity": row.received_quantity,
        "outstanding_quantity": outstanding,
    }


def _order_view(session: Session, oid: str, order_id: str) -> dict[str, Any]:
    order = _load_order(session, oid, order_id)
    return {
        "id": order.id,
        "supplier_id": order.supplier_id,
        "supplier_name": order.supplier_name,
        "status": order.status,
        "currency": order.currency,
        "reference": order.reference,
        "lines": [_line_view(row) for row in _load_lines(session, oid, order_id)],
        "created_at": order.created_at,
        "updated_at": order.updated_at,
    }


# ---------------------------------------------------------------------------
# Lifecycle: create / submit / cancel (never touch stock — spec §5.8.1(1))
# ---------------------------------------------------------------------------


def create_purchase_order(
    session: Session, ctx: TenantContext, *, payload: PurchaseOrderCreateRequest
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    supplier_name = _require_supplier(session, oid, str(payload.supplier_id))
    variant_cache: dict[str, None] = {}
    seen_variants: set[str] = set()
    for line in payload.lines:
        variant_id = str(line.variant_id)
        if variant_id in seen_variants:
            raise ValidationError(
                "duplicate variant in order lines",
                details=[{"field": "lines", "message": f"variant {variant_id} appears more than once"}],
            )
        seen_variants.add(variant_id)
        _require_variant(session, oid, variant_id, variant_cache)
    currency = session.execute(
        text("SELECT currency FROM organizations WHERE id = :oid"), {"oid": oid}
    ).scalar_one()
    header = session.execute(
        text(
            "INSERT INTO purchase_orders (organization_id, supplier_id, currency, reference) "
            "VALUES (:oid, :sid, :currency, :reference) RETURNING id"
        ),
        {"oid": oid, "sid": str(payload.supplier_id), "currency": currency, "reference": payload.reference},
    ).first()
    for line in payload.lines:
        session.execute(
            text(
                "INSERT INTO purchase_order_items "
                "(organization_id, order_id, variant_id, ordered_quantity, unit_cost) "
                "VALUES (:oid, :order_id, :vid, :qty, :cost)"
            ),
            {
                "oid": oid,
                "order_id": str(header.id),
                "vid": str(line.variant_id),
                "qty": line.ordered_quantity,
                "cost": line.unit_cost,
            },
        )
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="po.created",
        entity_type="purchase_order",
        entity_id=str(header.id),
        metadata={"supplier_id": str(payload.supplier_id), "line_count": len(payload.lines)},
    )
    order = _order_view(session, oid, str(header.id))
    order["supplier_name"] = supplier_name
    return order


def _transition(
    session: Session,
    ctx: TenantContext,
    *,
    order_id: str,
    allowed_from: tuple[str, ...],
    to_status: str,
    action: str,
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    order = _load_order(session, oid, order_id)
    if order.status not in allowed_from:
        raise ConflictError(
            f"cannot {action.split('.', 1)[1]} a purchase order in status '{order.status}'",
            code="invalid_state",
            details=[{"field": "status", "message": f"current status is '{order.status}'"}],
        )
    session.execute(
        text(
            "UPDATE purchase_orders SET status = :status, updated_at = now() "
            "WHERE organization_id = :oid AND id = :order_id"
        ),
        {"oid": oid, "order_id": order_id, "status": to_status},
    )
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action=action,
        entity_type="purchase_order",
        entity_id=order_id,
        metadata={"from": order.status, "to": to_status},
    )
    return _order_view(session, oid, order_id)


def submit_purchase_order(session: Session, ctx: TenantContext, *, order_id: str) -> dict[str, Any]:
    return _transition(
        session, ctx, order_id=order_id, allowed_from=("draft",), to_status="submitted", action="po.submitted"
    )


def cancel_purchase_order(session: Session, ctx: TenantContext, *, order_id: str) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    order = _load_order(session, oid, order_id)
    # Receipts are the more specific blocker: check them before the raw state
    # (spec 5.8: "409 once any receipt exists", even though receiving also
    # advances the status out of the cancellable set).
    receipt_count = session.execute(
        text("SELECT count(*) FROM goods_receipts WHERE organization_id = :oid AND order_id = :order_id"),
        {"oid": oid, "order_id": order_id},
    ).scalar_one()
    if receipt_count > 0:
        raise ConflictError(
            "cannot cancel a purchase order with posted receipts",
            code="receipt_exists",
            details=[{"field": "order_id", "message": f"{receipt_count} receipt(s) posted"}],
        )
    if order.status not in CANCELLABLE_STATUSES:
        raise ConflictError(
            f"cannot cancel a purchase order in status '{order.status}'",
            code="invalid_state",
            details=[{"field": "status", "message": f"current status is '{order.status}'"}],
        )
    session.execute(
        text(
            "UPDATE purchase_orders SET status = 'cancelled', updated_at = now() "
            "WHERE organization_id = :oid AND id = :order_id"
        ),
        {"oid": oid, "order_id": order_id},
    )
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="po.cancelled",
        entity_type="purchase_order",
        entity_id=order_id,
        metadata={"from": order.status, "to": "cancelled"},
    )
    return _order_view(session, oid, order_id)


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def get_purchase_order(session: Session, ctx: TenantContext, *, order_id: str) -> dict[str, Any]:
    return _order_view(session, str(ctx.organization_id), order_id)


def list_purchase_orders(
    session: Session,
    ctx: TenantContext,
    *,
    status: str | None,
    supplier_id: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    params: dict[str, Any] = {"oid": oid}
    clauses = ["o.organization_id = :oid"]
    if status:
        clauses.append("o.status = :status")
        params["status"] = status
    if supplier_id:
        clauses.append("o.supplier_id = :sid")
        params["sid"] = supplier_id
    where = " AND ".join(clauses)
    source = (
        "FROM purchase_orders o "
        "JOIN suppliers s ON s.id = o.supplier_id AND s.organization_id = o.organization_id"
    )
    total = session.execute(
        text(f"SELECT count(*) FROM purchase_orders o WHERE {where}"), params
    ).scalar_one()
    rows = session.execute(
        text(
            f"SELECT o.id, o.supplier_id, s.name AS supplier_name, o.status, o.currency, o.reference, "
            f"(SELECT count(*) FROM purchase_order_items i "
            f" WHERE i.organization_id = o.organization_id AND i.order_id = o.id) AS line_count, "
            f"o.created_at, o.updated_at {source} WHERE {where} "
            "ORDER BY o.created_at, o.id LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    items = [
        {
            "id": row.id,
            "supplier_id": row.supplier_id,
            "supplier_name": row.supplier_name,
            "status": row.status,
            "currency": row.currency,
            "reference": row.reference,
            "line_count": row.line_count,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


# ---------------------------------------------------------------------------
# Goods receipt posting (POST /purchase-orders/{id}/receive) — the only stock
# increase (spec §5.8.1(2)); one ACID transaction via StockService.apply.
# ---------------------------------------------------------------------------


def receive_goods(
    session: Session,
    ctx: TenantContext,
    *,
    order_id: str,
    payload: ReceiveCreateRequest,
    idempotency_key: str | None,
) -> ApplyResult:
    key = require_idempotency_key(idempotency_key)
    fingerprint = f"{order_id}:{payload.model_dump_json()}"
    oid = str(ctx.organization_id)
    warehouse_id = str(payload.warehouse_id)

    def body(stock: Any) -> dict[str, Any]:
        order = _load_order(session, oid, order_id)
        if order.status not in RECEIVABLE_STATUSES:
            raise ConflictError(
                f"cannot receive against a purchase order in status '{order.status}'",
                code="invalid_state",
                details=[{"field": "status", "message": f"current status is '{order.status}'"}],
            )
        _require_active_warehouse(session, oid, warehouse_id)
        # Lock the order's lines (deterministic order) so concurrent receipts
        # serialize on the outstanding arithmetic before any balance lock.
        items = session.execute(
            text(
                "SELECT id, variant_id, ordered_quantity, received_quantity "
                "FROM purchase_order_items WHERE organization_id = :oid AND order_id = :order_id "
                "ORDER BY id FOR UPDATE"
            ),
            {"oid": oid, "order_id": order_id},
        ).all()
        by_variant = {str(item.variant_id): item for item in items}
        seen_variants: set[str] = set()
        for line in payload.lines:
            variant_id = str(line.variant_id)
            # Duplicate lines would sum into stock while each per-line check
            # compares against the same stale received_quantity — rejecting
            # them keeps the order arithmetic and the stock ledger aligned.
            if variant_id in seen_variants:
                raise ValidationError(
                    "duplicate variant in receipt lines",
                    details=[{"field": "lines", "message": f"variant {variant_id} appears more than once"}],
                )
            seen_variants.add(variant_id)
            if variant_id not in by_variant:
                raise ValidationError(
                    "variant is not on this purchase order",
                    code="variant_not_on_order",
                    details=[{"field": "variant_id", "message": f"variant {line.variant_id} is not an order line"}],
                )
        over = []
        for line in payload.lines:
            item = by_variant[str(line.variant_id)]
            outstanding = item.ordered_quantity - item.received_quantity
            if line.quantity > outstanding:
                over.append(
                    {
                        "variant_id": str(line.variant_id),
                        "ordered_quantity": format(item.ordered_quantity, "f"),
                        "received_quantity": format(item.received_quantity, "f"),
                        "outstanding": format(outstanding, "f"),
                        "requested": format(line.quantity, "f"),
                    }
                )
        if over:
            raise ConflictError("receipt exceeds the outstanding quantity", code="over_receipt", details=over)

        header = session.execute(
            text(
                "INSERT INTO goods_receipts (organization_id, order_id, warehouse_id, idempotency_key) "
                "VALUES (:oid, :order_id, :wid, :key) RETURNING id, created_at"
            ),
            {"oid": oid, "order_id": order_id, "wid": warehouse_id, "key": key},
        ).first()
        specs: list[MovementSpec] = []
        for line in payload.lines:
            item = by_variant[str(line.variant_id)]
            session.execute(
                text(
                    "INSERT INTO goods_receipt_items (organization_id, receipt_id, order_item_id, quantity) "
                    "VALUES (:oid, :rid, :item_id, :qty)"
                ),
                {"oid": oid, "rid": str(header.id), "item_id": str(item.id), "qty": line.quantity},
            )
            specs.append(
                MovementSpec(
                    variant_id=str(line.variant_id),
                    warehouse_id=warehouse_id,
                    quantity=line.quantity,
                    type="receipt",
                    reference_type="receipt",
                    reference_id=str(header.id),
                )
            )
        balances, movement_ids = stock.mutate(specs)
        lines_out = []
        fully_received = True
        for i, line in enumerate(payload.lines):
            item = by_variant[str(line.variant_id)]
            new_received = item.received_quantity + line.quantity
            session.execute(
                text(
                    "UPDATE purchase_order_items SET received_quantity = :received, updated_at = now() "
                    "WHERE organization_id = :oid AND id = :item_id"
                ),
                {"oid": oid, "item_id": str(item.id), "received": new_received},
            )
            remaining = item.ordered_quantity - new_received
            if remaining > 0:
                fully_received = False
            lines_out.append(
                {
                    "variant_id": str(line.variant_id),
                    "quantity": format(line.quantity, "f"),
                    "movement_id": movement_ids[i],
                    "on_hand": format(balances[(str(line.variant_id), warehouse_id)], "f"),
                    "outstanding_quantity": format(remaining.quantize(QUANTUM), "f"),
                }
            )
        new_status = "received" if fully_received else "partially_received"
        session.execute(
            text(
                "UPDATE purchase_orders SET status = :status, updated_at = now() "
                "WHERE organization_id = :oid AND id = :order_id"
            ),
            {"oid": oid, "order_id": order_id, "status": new_status},
        )
        write_audit(
            session,
            organization_id=oid,
            actor_id=str(ctx.user.id),
            action="receipt.posted",
            entity_type="goods_receipt",
            entity_id=str(header.id),
            metadata={"order_id": order_id, "warehouse_id": warehouse_id, "line_count": len(payload.lines)},
        )
        return {
            "id": str(header.id),
            "order_id": order_id,
            "warehouse_id": warehouse_id,
            "order_status": new_status,
            "lines": lines_out,
            "created_at": header.created_at.isoformat(),
        }

    return stock_service.apply(
        session, ctx, scope="receipt", idempotency_key=key, request_fingerprint=fingerprint, body=body
    )
