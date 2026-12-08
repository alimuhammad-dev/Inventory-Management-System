"""analytics module service layer.

Read-only aggregations over tenant-scoped balances, movements and thresholds
(design §2.2.2.9, G10):

- unit-safe: on-hand is grouped by unit of measure and never summed across
  incompatible units (spec §5.10.1(2));
- valuation uses current unit costs and is labeled an estimate
  (spec §5.10.1(3)) — never accounting-grade COGS;
- low stock requires a reorder rule (D5): on_hand <= threshold;
- out of stock is on_hand = 0 regardless of rules;
- movement trends are daily, zero-filled over the requested window (default
  the last 14 days); no forecasting output anywhere (spec §5.10.1(6));
- empty organizations receive zeroed metrics and empty arrays — never
  fabricated data (spec §5.10.3(1)).

Cross-module reads go through the inventory service interface (list_levels /
list_movements); aggregations are grouped SQL over tenant-scoped tables with
RLS active (design §2.4: no materialized views in MVP).
"""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from inventory_os.core.errors import NotFoundError, ValidationError
from inventory_os.core.tenant_context import TenantContext
from inventory_os.modules.inventory import service as inventory_service

DEFAULT_TREND_DAYS = 14
MAX_TREND_DAYS = 366
GRANULARITIES = ("day",)
QUANTITY_QUANTUM = Decimal("0.000001")  # NUMERIC(18,6) storage scale
MONEY_QUANTUM = Decimal("0.0001")  # NUMERIC(18,4) money scale


def _as_utc(value: datetime) -> datetime:
    """Query-parsed datetimes may be naive; treat them as UTC (server UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _resolve_range(from_time: datetime | None, to_time: datetime | None) -> tuple[datetime, datetime]:
    """Default: the last 14 daily buckets ending now; explicit range validated."""
    if to_time is None:
        to_time = datetime.now(UTC)
    to_time = _as_utc(to_time)
    if from_time is None:
        from_time = to_time - timedelta(days=DEFAULT_TREND_DAYS - 1)
    from_time = _as_utc(from_time)
    if from_time > to_time:
        raise ValidationError(
            "from must be earlier than or equal to to",
            details=[{"field": "from", "message": "must precede or equal to"}],
        )
    if (to_time.date() - from_time.date()).days > MAX_TREND_DAYS:
        raise ValidationError(
            f"date range too large (at most {MAX_TREND_DAYS} days)",
            details=[{"field": "from", "message": f"range spans more than {MAX_TREND_DAYS} days"}],
        )
    return from_time, to_time


def _require_warehouse(session: Session, oid: str, warehouse_id: str | None) -> None:
    if warehouse_id is None:
        return
    row = session.execute(
        text("SELECT id FROM warehouses WHERE organization_id = :oid AND id = :wid"),
        {"oid": oid, "wid": warehouse_id},
    ).first()
    if row is None:
        raise NotFoundError("warehouse not found")


def _q6(value: Any) -> Decimal:
    return Decimal(value).quantize(QUANTITY_QUANTUM)


def _q4(value: Any) -> Decimal:
    return Decimal(value).quantize(MONEY_QUANTUM)


def _movement_trend(
    session: Session,
    oid: str,
    from_time: datetime,
    to_time: datetime,
    warehouse_id: str | None,
) -> list[dict[str, Any]]:
    """Daily inbound/outbound buckets, zero-filled over the window (UTC days)."""
    params: dict[str, Any] = {"oid": oid, "from_time": from_time, "to_time": to_time}
    clauses = ["m.organization_id = :oid", "m.occurred_at >= :from_time", "m.occurred_at <= :to_time"]
    if warehouse_id:
        clauses.append("m.warehouse_id = :wid")
        params["wid"] = warehouse_id
    rows = session.execute(
        text(
            f"""
            WITH days AS (
                SELECT generate_series(CAST(:from_time AS date), CAST(:to_time AS date), interval '1 day') AS day
            ), agg AS (
                SELECT CAST(m.occurred_at AS date) AS day,
                       sum(m.quantity) FILTER (WHERE m.quantity > 0) AS inbound,
                       sum(-m.quantity) FILTER (WHERE m.quantity < 0) AS outbound
                FROM stock_movements m
                WHERE {' AND '.join(clauses)}
                GROUP BY CAST(m.occurred_at AS date)
            )
            SELECT d.day, coalesce(a.inbound, 0) AS inbound, coalesce(a.outbound, 0) AS outbound
            FROM days d LEFT JOIN agg a ON a.day = d.day
            ORDER BY d.day
            """
        ),
        params,
    ).all()
    return [
        {"date": row.day, "inbound": _q6(row.inbound), "outbound": _q6(row.outbound)}
        for row in rows
    ]


def _recent_movements(
    session: Session,
    oid: str,
    from_time: datetime,
    to_time: datetime,
    warehouse_id: str | None,
) -> list[dict[str, Any]]:
    """The latest 10 movements in the window, newest first (own query: the
    inventory list endpoint paginates oldest-first, which is wrong here)."""
    params: dict[str, Any] = {"oid": oid, "from_time": from_time, "to_time": to_time}
    clauses = ["m.organization_id = :oid", "m.occurred_at >= :from_time", "m.occurred_at <= :to_time"]
    if warehouse_id:
        clauses.append("m.warehouse_id = :wid")
        params["wid"] = warehouse_id
    rows = session.execute(
        text(
            f"""
            SELECT m.id, m.variant_id, v.sku, m.warehouse_id, w.code AS warehouse_code,
                   m.quantity, m.type, m.reference_type, m.reference_id, m.actor_id, m.occurred_at
            FROM stock_movements m
            JOIN product_variants v ON v.id = m.variant_id AND v.organization_id = m.organization_id
            JOIN warehouses w ON w.id = m.warehouse_id AND w.organization_id = m.organization_id
            WHERE {' AND '.join(clauses)}
            ORDER BY m.occurred_at DESC, m.id DESC
            LIMIT 10
            """
        ),
        params,
    ).all()
    return [
        {
            "id": row.id,
            "variant_id": row.variant_id,
            "sku": row.sku,
            "warehouse_id": row.warehouse_id,
            "warehouse_code": row.warehouse_code,
            "quantity": row.quantity,
            "type": row.type,
            "reference_type": row.reference_type,
            "reference_id": row.reference_id,
            "actor_id": row.actor_id,
            "occurred_at": row.occurred_at,
        }
        for row in rows
    ]


def dashboard_summary(
    session: Session,
    ctx: TenantContext,
    *,
    from_time: datetime | None,
    to_time: datetime | None,
    warehouse_id: str | None,
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    resolved_from, resolved_to = _resolve_range(from_time, to_time)
    _require_warehouse(session, oid, warehouse_id)

    level_clause = " AND l.warehouse_id = :wid" if warehouse_id else ""
    level_params: dict[str, Any] = {"oid": oid}
    if warehouse_id:
        level_params["wid"] = warehouse_id

    total_active_skus = session.execute(
        text("SELECT count(*) FROM product_variants WHERE organization_id = :oid AND status = 'active'"),
        {"oid": oid},
    ).scalar_one()

    on_hand_rows = session.execute(
        text(
            f"""
            SELECT u.code AS unit_code, sum(l.on_hand) AS total_on_hand
            FROM inventory_levels l
            JOIN product_variants v ON v.id = l.variant_id AND v.organization_id = l.organization_id
            JOIN units_of_measure u ON u.id = v.unit_id AND u.organization_id = v.organization_id
            WHERE l.organization_id = :oid{level_clause}
            GROUP BY u.code
            ORDER BY u.code
            """
        ),
        level_params,
    ).all()

    counts = session.execute(
        text(
            f"""
            SELECT coalesce(sum(l.on_hand * v.cost_price), 0) AS estimated_value,
                   count(*) FILTER (WHERE r.id IS NOT NULL AND l.on_hand <= r.threshold) AS low_stock_count,
                   count(*) FILTER (WHERE l.on_hand = 0) AS out_of_stock_count
            FROM inventory_levels l
            JOIN product_variants v ON v.id = l.variant_id AND v.organization_id = l.organization_id
            LEFT JOIN reorder_rules r ON r.variant_id = l.variant_id AND r.warehouse_id = l.warehouse_id
                AND r.organization_id = l.organization_id
            WHERE l.organization_id = :oid{level_clause}
            """
        ),
        level_params,
    ).one()

    currency = session.execute(
        text("SELECT currency FROM organizations WHERE id = :oid"), {"oid": oid}
    ).scalar_one()

    trend = _movement_trend(session, oid, resolved_from, resolved_to, warehouse_id)

    recent = _recent_movements(session, oid, resolved_from, resolved_to, warehouse_id)

    breakdown_clause = " AND w.id = :wid" if warehouse_id else ""
    breakdown_rows = session.execute(
        text(
            f"""
            SELECT w.id AS warehouse_id, w.code,
                   count(DISTINCT l.variant_id) FILTER (WHERE l.on_hand > 0) AS sku_count_with_stock,
                   coalesce(sum(l.on_hand * v.cost_price), 0) AS estimated_value
            FROM warehouses w
            LEFT JOIN inventory_levels l ON l.warehouse_id = w.id AND l.organization_id = w.organization_id
            LEFT JOIN product_variants v ON v.id = l.variant_id AND v.organization_id = l.organization_id
            WHERE w.organization_id = :oid{breakdown_clause}
            GROUP BY w.id, w.code
            ORDER BY w.code
            """
        ),
        level_params,
    ).all()

    unit_rows = session.execute(
        text(
            f"""
            SELECT l.warehouse_id, u.code AS unit_code, sum(l.on_hand) AS total_on_hand
            FROM inventory_levels l
            JOIN product_variants v ON v.id = l.variant_id AND v.organization_id = l.organization_id
            JOIN units_of_measure u ON u.id = v.unit_id AND u.organization_id = v.organization_id
            WHERE l.organization_id = :oid{level_clause}
            GROUP BY l.warehouse_id, u.code
            """
        ),
        level_params,
    ).all()
    units_by_warehouse: dict[str, list[dict[str, Any]]] = {}
    for row in unit_rows:
        units_by_warehouse.setdefault(str(row.warehouse_id), []).append(
            {"unit_code": row.unit_code, "total_on_hand": _q6(row.total_on_hand)}
        )

    return {
        "total_active_skus": total_active_skus,
        "on_hand_by_unit": [
            {"unit_code": row.unit_code, "total_on_hand": _q6(row.total_on_hand)}
            for row in on_hand_rows
        ],
        "estimated_stock_value": {
            "amount": _q4(counts.estimated_value),
            "currency": currency,
            "label": "estimate",
        },
        "low_stock_count": counts.low_stock_count,
        "out_of_stock_count": counts.out_of_stock_count,
        "movement_trend": trend,
        "recent_movements": recent,
        "warehouse_breakdown": [
            {
                "warehouse_id": row.warehouse_id,
                "code": row.code,
                "sku_count_with_stock": row.sku_count_with_stock,
                "on_hand_by_unit": units_by_warehouse.get(str(row.warehouse_id), []),
                "estimated_value": _q4(row.estimated_value),
            }
            for row in breakdown_rows
        ],
    }


def stock_movement_trend(
    session: Session,
    ctx: TenantContext,
    *,
    from_time: datetime | None,
    to_time: datetime | None,
    granularity: str | None,
    warehouse_id: str | None,
) -> dict[str, Any]:
    if granularity is None:
        granularity = "day"
    if granularity not in GRANULARITIES:
        raise ValidationError(
            "granularity must be one of: " + ", ".join(GRANULARITIES),
            details=[{"field": "granularity", "message": "unsupported granularity"}],
        )
    oid = str(ctx.organization_id)
    resolved_from, resolved_to = _resolve_range(from_time, to_time)
    _require_warehouse(session, oid, warehouse_id)
    return {
        "from_time": resolved_from,
        "to_time": resolved_to,
        "granularity": granularity,
        "points": _movement_trend(session, oid, resolved_from, resolved_to, warehouse_id),
    }


def list_low_stock(
    session: Session,
    ctx: TenantContext,
    *,
    warehouse_id: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    """Paginated levels where a rule exists and on_hand <= threshold (D5)."""
    return inventory_service.list_levels(
        session,
        ctx,
        warehouse_id=warehouse_id,
        product_id=None,
        variant_id=None,
        low_stock=True,
        limit=limit,
        offset=offset,
    )
