"""sales module service layer.

Sales order lifecycle per the state machine in design §2.1.3.3 / spec
§5.9.1(3): create -> draft (NO stock change), confirm, cancel (only from
draft/confirmed, never once a fulfillment exists). Fulfillment posting is
the only stock decrease: it runs through the inventory StockService primitive
(scope="fulfillment") so idempotency, deterministic locking, and non-negative
validation are structural (design G9). Insufficient stock rejects the whole
fulfillment (the primitive raises 409 ``insufficient_stock`` with available
quantities and the savepoint rolls everything back — no partial deduction).

Over-shipping is rejected with the outstanding detail per line (409
``over_ship``).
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
from inventory_os.modules.sales.schemas import (
    FulfillCreateRequest,
    SalesOrderCreateRequest,
)

FULFILLABLE_STATUSES = ("confirmed", "partially_fulfilled")
CANCELLABLE_STATUSES = ("draft", "confirmed")
QUANTUM = Decimal("0.000001")


def _require_customer(session: Session, oid: str, customer_id: str) -> str:
    row = session.execute(
        text("SELECT id, name FROM customers WHERE organization_id = :oid AND id = :cid"),
        {"oid": oid, "cid": customer_id},
    ).first()
    if row is None:
        raise NotFoundError("customer not found")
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
            "SELECT o.id, o.customer_id, c.name AS customer_name, o.status, o.currency, "
            "o.reference, o.created_at, o.updated_at "
            "FROM sales_orders o "
            "JOIN customers c ON c.id = o.customer_id AND c.organization_id = o.organization_id "
            "WHERE o.organization_id = :oid AND o.id = :order_id"
        ),
        {"oid": oid, "order_id": order_id},
    ).first()
    if row is None:
        raise NotFoundError("sales order not found")
    return row


def _load_lines(session: Session, oid: str, order_id: str) -> list[Any]:
    return session.execute(
        text(
            "SELECT i.id, i.variant_id, v.sku, i.ordered_quantity, i.unit_price, i.fulfilled_quantity "
            "FROM sales_order_items i "
            "JOIN product_variants v ON v.id = i.variant_id AND v.organization_id = i.organization_id "
            "WHERE i.organization_id = :oid AND i.order_id = :order_id ORDER BY i.created_at, i.id"
        ),
        {"oid": oid, "order_id": order_id},
    ).all()


def _line_view(row: Any) -> dict[str, Any]:
    outstanding = row.ordered_quantity - row.fulfilled_quantity
    return {
        "id": row.id,
        "variant_id": row.variant_id,
        "sku": row.sku,
        "ordered_quantity": row.ordered_quantity,
        "unit_price": row.unit_price,
        "fulfilled_quantity": row.fulfilled_quantity,
        "outstanding_quantity": outstanding,
    }


def _order_view(session: Session, oid: str, order_id: str) -> dict[str, Any]:
    order = _load_order(session, oid, order_id)
    return {
        "id": order.id,
        "customer_id": order.customer_id,
        "customer_name": order.customer_name,
        "status": order.status,
        "currency": order.currency,
        "reference": order.reference,
        "lines": [_line_view(row) for row in _load_lines(session, oid, order_id)],
        "created_at": order.created_at,
        "updated_at": order.updated_at,
    }


# ---------------------------------------------------------------------------
# Lifecycle: create / confirm / cancel (never touch stock — spec §5.9.1(1))
# ---------------------------------------------------------------------------


def create_sales_order(
    session: Session, ctx: TenantContext, *, payload: SalesOrderCreateRequest
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    customer_name = _require_customer(session, oid, str(payload.customer_id))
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
            "INSERT INTO sales_orders (organization_id, customer_id, currency, reference) "
            "VALUES (:oid, :cid, :currency, :reference) RETURNING id"
        ),
        {"oid": oid, "cid": str(payload.customer_id), "currency": currency, "reference": payload.reference},
    ).first()
    for line in payload.lines:
        session.execute(
            text(
                "INSERT INTO sales_order_items "
                "(organization_id, order_id, variant_id, ordered_quantity, unit_price) "
                "VALUES (:oid, :order_id, :vid, :qty, :price)"
            ),
            {
                "oid": oid,
                "order_id": str(header.id),
                "vid": str(line.variant_id),
                "qty": line.ordered_quantity,
                "price": line.unit_price,
            },
        )
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="so.created",
        entity_type="sales_order",
        entity_id=str(header.id),
        metadata={"customer_id": str(payload.customer_id), "line_count": len(payload.lines)},
    )
    order = _order_view(session, oid, str(header.id))
    order["customer_name"] = customer_name
    return order


def confirm_sales_order(session: Session, ctx: TenantContext, *, order_id: str) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    order = _load_order(session, oid, order_id)
    if order.status != "draft":
        raise ConflictError(
            f"cannot confirm a sales order in status '{order.status}'",
            code="invalid_state",
            details=[{"field": "status", "message": f"current status is '{order.status}'"}],
        )
    session.execute(
        text(
            "UPDATE sales_orders SET status = 'confirmed', updated_at = now() "
            "WHERE organization_id = :oid AND id = :order_id"
        ),
        {"oid": oid, "order_id": order_id},
    )
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="so.confirmed",
        entity_type="sales_order",
        entity_id=order_id,
        metadata={"from": order.status, "to": "confirmed"},
    )
    return _order_view(session, oid, order_id)


def cancel_sales_order(session: Session, ctx: TenantContext, *, order_id: str) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    order = _load_order(session, oid, order_id)
    # Fulfillments are the more specific blocker: check them before the raw
    # state (spec 5.9: "409 once fulfillments exist", even though fulfilling
    # also advances the status out of the cancellable set).
    fulfillment_count = session.execute(
        text("SELECT count(*) FROM fulfillments WHERE organization_id = :oid AND order_id = :order_id"),
        {"oid": oid, "order_id": order_id},
    ).scalar_one()
    if fulfillment_count > 0:
        raise ConflictError(
            "cannot cancel a sales order with posted fulfillments",
            code="fulfillment_exists",
            details=[{"field": "order_id", "message": f"{fulfillment_count} fulfillment(s) posted"}],
        )
    if order.status not in CANCELLABLE_STATUSES:
        raise ConflictError(
            f"cannot cancel a sales order in status '{order.status}'",
            code="invalid_state",
            details=[{"field": "status", "message": f"current status is '{order.status}'"}],
        )
    session.execute(
        text(
            "UPDATE sales_orders SET status = 'cancelled', updated_at = now() "
            "WHERE organization_id = :oid AND id = :order_id"
        ),
        {"oid": oid, "order_id": order_id},
    )
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="so.cancelled",
        entity_type="sales_order",
        entity_id=order_id,
        metadata={"from": order.status, "to": "cancelled"},
    )
    return _order_view(session, oid, order_id)


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def get_sales_order(session: Session, ctx: TenantContext, *, order_id: str) -> dict[str, Any]:
    return _order_view(session, str(ctx.organization_id), order_id)


def list_sales_orders(
    session: Session,
    ctx: TenantContext,
    *,
    status: str | None,
    customer_id: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    params: dict[str, Any] = {"oid": oid}
    clauses = ["o.organization_id = :oid"]
    if status:
        clauses.append("o.status = :status")
        params["status"] = status
    if customer_id:
        clauses.append("o.customer_id = :cid")
        params["cid"] = customer_id
    where = " AND ".join(clauses)
    source = (
        "FROM sales_orders o "
        "JOIN customers c ON c.id = o.customer_id AND c.organization_id = o.organization_id"
    )
    total = session.execute(
        text(f"SELECT count(*) FROM sales_orders o WHERE {where}"), params
    ).scalar_one()
    rows = session.execute(
        text(
            f"SELECT o.id, o.customer_id, c.name AS customer_name, o.status, o.currency, o.reference, "
            f"(SELECT count(*) FROM sales_order_items i "
            f" WHERE i.organization_id = o.organization_id AND i.order_id = o.id) AS line_count, "
            f"o.created_at, o.updated_at {source} WHERE {where} "
            "ORDER BY o.created_at, o.id LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    items = [
        {
            "id": row.id,
            "customer_id": row.customer_id,
            "customer_name": row.customer_name,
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
# Fulfillment posting (POST /sales-orders/{id}/fulfill) — the only stock
# decrease (spec §5.9.1(2)); one ACID transaction via StockService.apply.
# ---------------------------------------------------------------------------


def fulfill_order(
    session: Session,
    ctx: TenantContext,
    *,
    order_id: str,
    payload: FulfillCreateRequest,
    idempotency_key: str | None,
) -> ApplyResult:
    key = require_idempotency_key(idempotency_key)
    fingerprint = f"{order_id}:{payload.model_dump_json()}"
    oid = str(ctx.organization_id)
    warehouse_id = str(payload.warehouse_id)

    def body(stock: Any) -> dict[str, Any]:
        order = _load_order(session, oid, order_id)
        if order.status not in FULFILLABLE_STATUSES:
            raise ConflictError(
                f"cannot fulfill a sales order in status '{order.status}'",
                code="invalid_state",
                details=[{"field": "status", "message": f"current status is '{order.status}'"}],
            )
        _require_active_warehouse(session, oid, warehouse_id)
        # Lock the order's lines (deterministic order) so concurrent
        # fulfillments serialize on the outstanding arithmetic first.
        items = session.execute(
            text(
                "SELECT id, variant_id, ordered_quantity, fulfilled_quantity "
                "FROM sales_order_items WHERE organization_id = :oid AND order_id = :order_id "
                "ORDER BY id FOR UPDATE"
            ),
            {"oid": oid, "order_id": order_id},
        ).all()
        by_variant = {str(item.variant_id): item for item in items}
        seen_variants: set[str] = set()
        for line in payload.lines:
            variant_id = str(line.variant_id)
            # Duplicate lines would sum into stock while each per-line check
            # compares against the same stale fulfilled_quantity — rejecting
            # them keeps the order arithmetic and the stock ledger aligned.
            if variant_id in seen_variants:
                raise ValidationError(
                    "duplicate variant in fulfillment lines",
                    details=[{"field": "lines", "message": f"variant {variant_id} appears more than once"}],
                )
            seen_variants.add(variant_id)
            if variant_id not in by_variant:
                raise ValidationError(
                    "variant is not on this sales order",
                    code="variant_not_on_order",
                    details=[{"field": "variant_id", "message": f"variant {line.variant_id} is not an order line"}],
                )
        over = []
        for line in payload.lines:
            item = by_variant[str(line.variant_id)]
            outstanding = item.ordered_quantity - item.fulfilled_quantity
            if line.quantity > outstanding:
                over.append(
                    {
                        "variant_id": str(line.variant_id),
                        "ordered_quantity": format(item.ordered_quantity, "f"),
                        "fulfilled_quantity": format(item.fulfilled_quantity, "f"),
                        "outstanding": format(outstanding, "f"),
                        "requested": format(line.quantity, "f"),
                    }
                )
        if over:
            raise ConflictError("fulfillment exceeds the outstanding quantity", code="over_ship", details=over)

        header = session.execute(
            text(
                "INSERT INTO fulfillments (organization_id, order_id, warehouse_id, idempotency_key) "
                "VALUES (:oid, :order_id, :wid, :key) RETURNING id, created_at"
            ),
            {"oid": oid, "order_id": order_id, "wid": warehouse_id, "key": key},
        ).first()
        specs: list[MovementSpec] = []
        for line in payload.lines:
            item = by_variant[str(line.variant_id)]
            session.execute(
                text(
                    "INSERT INTO fulfillment_items (organization_id, fulfillment_id, order_item_id, quantity) "
                    "VALUES (:oid, :fid, :item_id, :qty)"
                ),
                {"oid": oid, "fid": str(header.id), "item_id": str(item.id), "qty": line.quantity},
            )
            specs.append(
                MovementSpec(
                    variant_id=str(line.variant_id),
                    warehouse_id=warehouse_id,
                    quantity=-line.quantity,
                    type="fulfillment",
                    reference_type="fulfillment",
                    reference_id=str(header.id),
                )
            )
        # The primitive validates non-negative AFTER locking; any insufficient
        # line raises 409 insufficient_stock and the savepoint rolls the whole
        # fulfillment back (no partial deduction — spec §5.9.3(3)).
        balances, movement_ids = stock.mutate(specs)
        lines_out = []
        fully_fulfilled = True
        for i, line in enumerate(payload.lines):
            item = by_variant[str(line.variant_id)]
            new_fulfilled = item.fulfilled_quantity + line.quantity
            session.execute(
                text(
                    "UPDATE sales_order_items SET fulfilled_quantity = :fulfilled, updated_at = now() "
                    "WHERE organization_id = :oid AND id = :item_id"
                ),
                {"oid": oid, "item_id": str(item.id), "fulfilled": new_fulfilled},
            )
            remaining = item.ordered_quantity - new_fulfilled
            if remaining > 0:
                fully_fulfilled = False
            lines_out.append(
                {
                    "variant_id": str(line.variant_id),
                    "quantity": format(line.quantity, "f"),
                    "movement_id": movement_ids[i],
                    "on_hand": format(balances[(str(line.variant_id), warehouse_id)], "f"),
                    "outstanding_quantity": format(remaining.quantize(QUANTUM), "f"),
                }
            )
        new_status = "fulfilled" if fully_fulfilled else "partially_fulfilled"
        session.execute(
            text(
                "UPDATE sales_orders SET status = :status, updated_at = now() "
                "WHERE organization_id = :oid AND id = :order_id"
            ),
            {"oid": oid, "order_id": order_id, "status": new_status},
        )
        write_audit(
            session,
            organization_id=oid,
            actor_id=str(ctx.user.id),
            action="fulfillment.posted",
            entity_type="fulfillment",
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
        session, ctx, scope="fulfillment", idempotency_key=key, request_fingerprint=fingerprint, body=body
    )
