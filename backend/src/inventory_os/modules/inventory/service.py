"""inventory module service layer.

StockService.apply is the single stock-mutation primitive (design §2.1.3.2).
Every balance change in the system — adjustment, transfer, and later receipt
and fulfillment — flows through it, making the spec §5.7.1 invariants
structural rather than per-endpoint discipline:

- idempotency-key claim with request-fingerprint replay (D2): same key +
  same fingerprint returns the stored response without double application;
  same key + different fingerprint is a 409;
- lazy upsert of missing balance rows, then SELECT ... FOR UPDATE over the
  sorted (variant_id, warehouse_id) set — a deterministic total order that
  structurally minimizes deadlocks;
- non-negative validation before anything is recorded (409 insufficient_stock
  with available quantities, nothing written);
- immutable signed movements appended in the same transaction;
- response snapshot stored on the idempotency record in the same transaction;
- bounded deadlock/serialization retry (<=2) re-running the entire operation
  including validation.

No endpoint anywhere accepts an absolute on-hand quantity (spec §5.7.1(2));
opening balances are adjustments with reason "opening_balance".
"""
import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlmodel import Session

from inventory_os.core.audit import write_audit
from inventory_os.core.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from inventory_os.core.tenant_context import TenantContext
from inventory_os.modules.inventory.schemas import (
    AdjustmentCreateRequest,
    TransferCreateRequest,
)

DEADLOCK_SQLSTATES = ("40P01", "40001")
IDEMPOTENCY_CONSTRAINT = "idempotency_keys_organization_id_scope_key_key"
MAX_RETRIES = 2
MAX_KEY_LENGTH = 200
QUANTUM = Decimal("0.000001")  # NUMERIC(18,6) storage scale — no rounding drift


@dataclass(frozen=True)
class MovementSpec:
    """One immutable signed movement to append (spec §5.2 StockMovement)."""

    variant_id: str
    warehouse_id: str
    quantity: Decimal
    type: str  # receipt | fulfillment | transfer_out | transfer_in | adjustment
    reference_type: str
    reference_id: str | None


@dataclass(frozen=True)
class ApplyResult:
    response: dict[str, Any]  # JSON-safe wire payload (also the replay snapshot)
    replayed: bool


def aggregate_deltas(specs: list[MovementSpec]) -> dict[tuple[str, str], Decimal]:
    """Sum movement quantities per (variant_id, warehouse_id)."""
    deltas: dict[tuple[str, str], Decimal] = {}
    for spec in specs:
        key = (spec.variant_id, spec.warehouse_id)
        deltas[key] = deltas.get(key, Decimal(0)) + spec.quantity
    return deltas


def deterministic_pairs(deltas: dict[tuple[str, str], Decimal]) -> list[tuple[str, str]]:
    """The affected balance rows as one sorted set — the lock order (design
    §2.1.3.2 deterministic locking)."""
    return sorted(deltas)


def require_idempotency_key(value: str | None) -> str:
    if value is None or not value.strip():
        raise ValidationError(
            "Idempotency-Key header is required",
            details=[{"field": "idempotency_key", "message": "required for stock mutations"}],
        )
    key = value.strip()
    if len(key) > MAX_KEY_LENGTH:
        raise ValidationError(
            "Idempotency-Key is too long",
            details=[{"field": "idempotency_key", "message": f"at most {MAX_KEY_LENGTH} characters"}],
        )
    return key


class _StockMutator:
    """Balance-mutation core; only instantiated inside StockService.apply."""

    def __init__(self, session: Session, organization_id: str, actor_id: str, idempotency_key: str) -> None:
        self._session = session
        self._organization_id = organization_id
        self._actor_id = actor_id
        self._idempotency_key = idempotency_key

    def mutate(
        self, specs: list[MovementSpec]
    ) -> tuple[dict[tuple[str, str], Decimal], list[str]]:
        """Upsert missing balances -> lock in deterministic order -> validate
        non-negative -> append movements -> update balances. Returns the
        resulting on-hand per (variant, warehouse) and the movement id per
        spec (same order as ``specs``)."""
        if not specs:
            raise ValidationError("at least one movement is required")
        session = self._session
        oid = self._organization_id
        deltas = aggregate_deltas(specs)
        pairs = deterministic_pairs(deltas)

        # 1. Lazily create absent balance rows (design lifecycle policy).
        for variant_id, warehouse_id in pairs:
            session.execute(
                text(
                    "INSERT INTO inventory_levels (organization_id, variant_id, warehouse_id, on_hand) "
                    "VALUES (:oid, :vid, :wid, 0) "
                    "ON CONFLICT (organization_id, variant_id, warehouse_id) DO NOTHING"
                ),
                {"oid": oid, "vid": variant_id, "wid": warehouse_id},
            )

        # 2. Lock every affected balance as one sorted set (FOR UPDATE).
        clauses = " OR ".join(
            f"(variant_id = :v{i} AND warehouse_id = :w{i})" for i in range(len(pairs))
        )
        params: dict[str, Any] = {"oid": oid}
        for i, (variant_id, warehouse_id) in enumerate(pairs):
            params[f"v{i}"] = variant_id
            params[f"w{i}"] = warehouse_id
        rows = session.execute(
            text(
                "SELECT variant_id, warehouse_id, on_hand FROM inventory_levels "
                f"WHERE organization_id = :oid AND ({clauses}) "
                "ORDER BY variant_id, warehouse_id FOR UPDATE"
            ),
            params,
        ).all()
        current = {(str(row.variant_id), str(row.warehouse_id)): row.on_hand for row in rows}

        # 3. Non-negative validation before anything is recorded (D12).
        insufficient = []
        for pair in pairs:
            if current[pair] + deltas[pair] < 0:
                insufficient.append(
                    {
                        "variant_id": pair[0],
                        "warehouse_id": pair[1],
                        "available": format(current[pair], "f"),
                        "requested": format(deltas[pair], "f"),
                    }
                )
        if insufficient:
            raise ConflictError("insufficient stock", code="insufficient_stock", details=insufficient)

        # 4. Append immutable signed movements (one per spec).
        movement_ids: list[str] = []
        for spec in specs:
            row = session.execute(
                text(
                    "INSERT INTO stock_movements "
                    "(organization_id, variant_id, warehouse_id, quantity, type, "
                    " reference_type, reference_id, actor_id, idempotency_key) "
                    "VALUES (:oid, :vid, :wid, :qty, :type, :rtype, :rid, :actor, :key) "
                    "RETURNING id"
                ),
                {
                    "oid": oid,
                    "vid": spec.variant_id,
                    "wid": spec.warehouse_id,
                    "qty": spec.quantity,
                    "type": spec.type,
                    "rtype": spec.reference_type,
                    "rid": spec.reference_id,
                    "actor": self._actor_id,
                    "key": self._idempotency_key,
                },
            ).first()
            movement_ids.append(str(row.id))

        # 5. Atomic balance arithmetic (row locks held until commit).
        for pair in pairs:
            session.execute(
                text(
                    "UPDATE inventory_levels SET on_hand = on_hand + :delta, updated_at = now() "
                    "WHERE organization_id = :oid AND variant_id = :vid AND warehouse_id = :wid"
                ),
                {"oid": oid, "vid": pair[0], "wid": pair[1], "delta": deltas[pair]},
            )
        balances = {pair: (current[pair] + deltas[pair]).quantize(QUANTUM) for pair in pairs}
        return balances, movement_ids


class StockService:
    """The stock-mutation primitive (design §2.1.3.2).

    ``body`` is the operation closure (adjustment, transfer, and later
    receipt/fulfillment) that performs all operation work — including its
    stock changes through the mutator — and returns the JSON-safe response
    dict. ``apply`` wraps it with the idempotency claim + replay, a
    savepoint, the bounded deadlock retry, and response-snapshot storage,
    all inside the caller's request transaction.
    """

    def apply(
        self,
        session: Session,
        ctx: TenantContext,
        *,
        scope: str,
        idempotency_key: str,
        request_fingerprint: str,
        body: Callable[[_StockMutator], dict[str, Any]],
    ) -> ApplyResult:
        oid = str(ctx.organization_id)
        for attempt in range(MAX_RETRIES + 1):
            nested = session.begin_nested()
            try:
                session.execute(
                    text(
                        "INSERT INTO idempotency_keys "
                        "(organization_id, scope, key, request_fingerprint) "
                        "VALUES (:oid, :scope, :key, :fingerprint)"
                    ),
                    {"oid": oid, "scope": scope, "key": idempotency_key, "fingerprint": request_fingerprint},
                )
                mutator = _StockMutator(session, oid, str(ctx.user.id), idempotency_key)
                response = body(mutator)
                session.execute(
                    text(
                        "UPDATE idempotency_keys SET response_snapshot = CAST(:snapshot AS jsonb), "
                        "updated_at = now() "
                        "WHERE organization_id = :oid AND scope = :scope AND key = :key"
                    ),
                    {
                        "oid": oid,
                        "scope": scope,
                        "key": idempotency_key,
                        "snapshot": json.dumps(response),
                    },
                )
                nested.commit()
                return ApplyResult(response=response, replayed=False)
            except IntegrityError as exc:
                nested.rollback()
                if _is_idempotency_conflict(exc):
                    return self._replay_or_conflict(session, oid, scope, idempotency_key, request_fingerprint)
                raise
            except OperationalError as exc:
                nested.rollback()
                if getattr(exc.orig, "sqlstate", None) in DEADLOCK_SQLSTATES and attempt < MAX_RETRIES:
                    continue
                raise ServiceUnavailableError("concurrent operations conflicted; please retry") from exc
            except Exception:
                nested.rollback()
                raise
        raise ServiceUnavailableError("concurrent operations conflicged; please retry")

    def _replay_or_conflict(
        self, session: Session, oid: str, scope: str, key: str, fingerprint: str
    ) -> ApplyResult:
        row = session.execute(
            text(
                "SELECT request_fingerprint, response_snapshot FROM idempotency_keys "
                "WHERE organization_id = :oid AND scope = :scope AND key = :key"
            ),
            {"oid": oid, "scope": scope, "key": key},
        ).first()
        if row is None:
            raise ConflictError("idempotency key conflict", code="idempotency_key_conflict")
        if row.request_fingerprint != fingerprint:
            raise ConflictError(
                "this idempotency key was already used for a different request",
                code="idempotency_key_conflict",
            )
        if row.response_snapshot is None:
            raise ConflictError(
                "the original operation for this key did not complete",
                code="idempotency_key_conflict",
            )
        return ApplyResult(response=row.response_snapshot, replayed=True)


def _is_idempotency_conflict(exc: IntegrityError) -> bool:
    if getattr(exc.orig, "sqlstate", None) != "23505":
        return False
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == IDEMPOTENCY_CONSTRAINT


stock_service = StockService()


# ---------------------------------------------------------------------------
# Referenced-record checks (RLS hides cross-tenant rows -> 404)
# ---------------------------------------------------------------------------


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


def _require_active_warehouse(session: Session, oid: str, warehouse_id: str, cache: dict[str, str]) -> None:
    if warehouse_id in cache:
        return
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
    cache[warehouse_id] = row.status


# ---------------------------------------------------------------------------
# Adjustments (POST /inventory/adjustments)
# ---------------------------------------------------------------------------


def create_adjustment(
    session: Session, ctx: TenantContext, *, payload: AdjustmentCreateRequest, idempotency_key: str | None
) -> ApplyResult:
    key = require_idempotency_key(idempotency_key)
    fingerprint = payload.model_dump_json()
    oid = str(ctx.organization_id)

    def body(stock: _StockMutator) -> dict[str, Any]:
        variant_cache: dict[str, None] = {}
        warehouse_cache: dict[str, str] = {}
        for line in payload.lines:
            _require_variant(session, oid, str(line.variant_id), variant_cache)
            _require_active_warehouse(session, oid, str(line.warehouse_id), warehouse_cache)
        header = session.execute(
            text(
                "INSERT INTO stock_adjustments (organization_id, reason, reference, idempotency_key) "
                "VALUES (:oid, :reason, :reference, :key) RETURNING id, created_at"
            ),
            {"oid": oid, "reason": payload.reason, "reference": payload.reference, "key": key},
        ).first()
        specs: list[MovementSpec] = []
        for line in payload.lines:
            session.execute(
                text(
                    "INSERT INTO stock_adjustment_items "
                    "(organization_id, adjustment_id, variant_id, warehouse_id, quantity) "
                    "VALUES (:oid, :aid, :vid, :wid, :qty)"
                ),
                {
                    "oid": oid,
                    "aid": str(header.id),
                    "vid": str(line.variant_id),
                    "wid": str(line.warehouse_id),
                    "qty": line.quantity,
                },
            )
            specs.append(
                MovementSpec(
                    variant_id=str(line.variant_id),
                    warehouse_id=str(line.warehouse_id),
                    quantity=line.quantity,
                    type="adjustment",
                    reference_type="adjustment",
                    reference_id=str(header.id),
                )
            )
        balances, movement_ids = stock.mutate(specs)
        lines_out = []
        for i, line in enumerate(payload.lines):
            on_hand = balances[(str(line.variant_id), str(line.warehouse_id))]
            lines_out.append(
                {
                    "variant_id": str(line.variant_id),
                    "warehouse_id": str(line.warehouse_id),
                    "quantity": format(line.quantity, "f"),
                    "movement_id": movement_ids[i],
                    "on_hand": format(on_hand, "f"),
                }
            )
        write_audit(
            session,
            organization_id=oid,
            actor_id=str(ctx.user.id),
            action="stock.adjusted",
            entity_type="stock_adjustment",
            entity_id=str(header.id),
            metadata={"reason": payload.reason, "line_count": len(payload.lines)},
        )
        return {
            "id": str(header.id),
            "reason": payload.reason,
            "reference": payload.reference,
            "status": "completed",
            "lines": lines_out,
            "created_at": header.created_at.isoformat(),
        }

    return stock_service.apply(
        session, ctx, scope="adjustment", idempotency_key=key, request_fingerprint=fingerprint, body=body
    )


# ---------------------------------------------------------------------------
# Transfers (POST /inventory/transfers)
# ---------------------------------------------------------------------------


def create_transfer(
    session: Session, ctx: TenantContext, *, payload: TransferCreateRequest, idempotency_key: str | None
) -> ApplyResult:
    key = require_idempotency_key(idempotency_key)
    source = str(payload.source_warehouse_id)
    destination = str(payload.destination_warehouse_id)
    if source == destination:
        raise ValidationError(
            "source and destination warehouses must differ",
            code="same_warehouse",
            details=[{"field": "destination_warehouse_id", "message": "must differ from the source warehouse"}],
        )
    fingerprint = payload.model_dump_json()
    oid = str(ctx.organization_id)

    def body(stock: _StockMutator) -> dict[str, Any]:
        warehouse_cache: dict[str, str] = {}
        _require_active_warehouse(session, oid, source, warehouse_cache)
        _require_active_warehouse(session, oid, destination, warehouse_cache)
        variant_cache: dict[str, None] = {}
        for line in payload.lines:
            _require_variant(session, oid, str(line.variant_id), variant_cache)
        header = session.execute(
            text(
                "INSERT INTO stock_transfers "
                "(organization_id, source_warehouse_id, destination_warehouse_id, idempotency_key) "
                "VALUES (:oid, :src, :dst, :key) RETURNING id, created_at"
            ),
            {"oid": oid, "src": source, "dst": destination, "key": key},
        ).first()
        specs: list[MovementSpec] = []
        for line in payload.lines:
            session.execute(
                text(
                    "INSERT INTO stock_transfer_items "
                    "(organization_id, transfer_id, variant_id, quantity) "
                    "VALUES (:oid, :tid, :vid, :qty)"
                ),
                {"oid": oid, "tid": str(header.id), "vid": str(line.variant_id), "qty": line.quantity},
            )
            specs.append(
                MovementSpec(
                    variant_id=str(line.variant_id),
                    warehouse_id=source,
                    quantity=-line.quantity,
                    type="transfer_out",
                    reference_type="transfer",
                    reference_id=str(header.id),
                )
            )
            specs.append(
                MovementSpec(
                    variant_id=str(line.variant_id),
                    warehouse_id=destination,
                    quantity=line.quantity,
                    type="transfer_in",
                    reference_type="transfer",
                    reference_id=str(header.id),
                )
            )
        balances, movement_ids = stock.mutate(specs)
        lines_out = []
        for i, line in enumerate(payload.lines):
            lines_out.append(
                {
                    "variant_id": str(line.variant_id),
                    "quantity": format(line.quantity, "f"),
                    "out_movement_id": movement_ids[2 * i],
                    "in_movement_id": movement_ids[2 * i + 1],
                    "source_on_hand": format(balances[(str(line.variant_id), source)], "f"),
                    "destination_on_hand": format(balances[(str(line.variant_id), destination)], "f"),
                }
            )
        write_audit(
            session,
            organization_id=oid,
            actor_id=str(ctx.user.id),
            action="stock.transferred",
            entity_type="stock_transfer",
            entity_id=str(header.id),
            metadata={"source": source, "destination": destination, "line_count": len(payload.lines)},
        )
        return {
            "id": str(header.id),
            "source_warehouse_id": source,
            "destination_warehouse_id": destination,
            "status": "completed",
            "lines": lines_out,
            "created_at": header.created_at.isoformat(),
        }

    return stock_service.apply(
        session, ctx, scope="transfer", idempotency_key=key, request_fingerprint=fingerprint, body=body
    )

# ---------------------------------------------------------------------------
# Reads: levels and movements (design §2.2.2.6)
# ---------------------------------------------------------------------------

MOVEMENT_TYPES = ("receipt", "fulfillment", "transfer_out", "transfer_in", "adjustment")

_LEVEL_FIELDS = """l.id, l.variant_id, v.sku, v.product_id, p.name AS product_name,
l.warehouse_id, w.code AS warehouse_code, w.name AS warehouse_name,
l.on_hand, u.code AS unit_code,
r.id AS rule_id, r.threshold, r.reorder_quantity,
r.created_at AS rule_created_at, r.updated_at AS rule_updated_at"""

_LEVEL_SOURCE = f"""{_LEVEL_FIELDS}
FROM inventory_levels l
JOIN product_variants v ON v.id = l.variant_id AND v.organization_id = l.organization_id
JOIN products p ON p.id = v.product_id AND p.organization_id = l.organization_id
JOIN units_of_measure u ON u.id = v.unit_id AND u.organization_id = l.organization_id
JOIN warehouses w ON w.id = l.warehouse_id AND w.organization_id = l.organization_id
LEFT JOIN reorder_rules r ON r.variant_id = l.variant_id AND r.warehouse_id = l.warehouse_id
    AND r.organization_id = l.organization_id"""


def _level_view(row: Any) -> dict[str, Any]:
    rule = None
    if row.rule_id is not None:
        rule = {
            "id": row.rule_id,
            "variant_id": row.variant_id,
            "warehouse_id": row.warehouse_id,
            "threshold": row.threshold,
            "reorder_quantity": row.reorder_quantity,
            "created_at": row.rule_created_at,
            "updated_at": row.rule_updated_at,
        }
    return {
        "id": row.id,
        "variant_id": row.variant_id,
        "sku": row.sku,
        "product_id": row.product_id,
        "product_name": row.product_name,
        "warehouse_id": row.warehouse_id,
        "warehouse_code": row.warehouse_code,
        "warehouse_name": row.warehouse_name,
        "on_hand": row.on_hand,
        "unit_code": row.unit_code,
        "reorder_rule": rule,
    }


def list_levels(
    session: Session,
    ctx: TenantContext,
    *,
    warehouse_id: str | None,
    product_id: str | None,
    variant_id: str | None,
    low_stock: bool,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["l.organization_id = :oid"]
    if warehouse_id:
        clauses.append("l.warehouse_id = :wh")
        params["wh"] = warehouse_id
    if product_id:
        clauses.append("v.product_id = :pid")
        params["pid"] = product_id
    if variant_id:
        clauses.append("l.variant_id = :vid")
        params["vid"] = variant_id
    if low_stock:
        # Low stock requires a rule (D5): on_hand <= threshold.
        clauses.append("r.id IS NOT NULL AND l.on_hand <= r.threshold")
    where = " AND ".join(clauses)
    base_sql = f"SELECT {_LEVEL_SOURCE} WHERE {where}"
    total = session.execute(
        text(f"SELECT count(*) FROM ({base_sql}) c"), params
    ).scalar_one()
    rows = session.execute(
        text(f"{base_sql} ORDER BY l.created_at, l.id LIMIT :limit OFFSET :offset"),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return {"items": [_level_view(row) for row in rows], "total": total, "limit": limit, "offset": offset}


_MOVEMENT_FIELDS = """m.id, m.variant_id, v.sku, m.warehouse_id, w.code AS warehouse_code,
m.quantity, m.type, m.reference_type, m.reference_id, m.actor_id, m.occurred_at"""


def _movement_view(row: Any) -> dict[str, Any]:
    return {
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


def list_movements(
    session: Session,
    ctx: TenantContext,
    *,
    variant_id: str | None,
    warehouse_id: str | None,
    movement_type: str | None,
    reference_type: str | None,
    reference_id: str | None,
    from_time: Any,
    to_time: Any,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    if movement_type is not None and movement_type not in MOVEMENT_TYPES:
        raise ValidationError(
            "type must be one of: " + ", ".join(MOVEMENT_TYPES),
            details=[{"field": "type", "message": "unsupported movement type"}],
        )
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["m.organization_id = :oid"]
    if variant_id:
        clauses.append("m.variant_id = :vid")
        params["vid"] = variant_id
    if warehouse_id:
        clauses.append("m.warehouse_id = :wid")
        params["wid"] = warehouse_id
    if movement_type:
        clauses.append("m.type = :type")
        params["type"] = movement_type
    if reference_type:
        clauses.append("m.reference_type = :rtype")
        params["rtype"] = reference_type
    if reference_id:
        clauses.append("m.reference_id = :rid")
        params["rid"] = reference_id
    if from_time is not None:
        clauses.append("m.occurred_at >= :from_time")
        params["from_time"] = from_time
    if to_time is not None:
        clauses.append("m.occurred_at <= :to_time")
        params["to_time"] = to_time
    where = " AND ".join(clauses)
    joins = (
        "FROM stock_movements m "
        "JOIN product_variants v ON v.id = m.variant_id AND v.organization_id = m.organization_id "
        "JOIN warehouses w ON w.id = m.warehouse_id AND w.organization_id = m.organization_id"
    )
    total = session.execute(
        text(f"SELECT count(*) FROM stock_movements m WHERE {where}"), params
    ).scalar_one()
    rows = session.execute(
        text(
            f"SELECT {_MOVEMENT_FIELDS} {joins} WHERE {where} "
            "ORDER BY m.occurred_at, m.id LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return {
        "items": [_movement_view(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# ---------------------------------------------------------------------------
# Reorder rules (top-level /reorder-rules)
# ---------------------------------------------------------------------------

RULE_FIELDS = "id, variant_id, warehouse_id, threshold, reorder_quantity, created_at, updated_at"


def _rule_view(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "variant_id": row.variant_id,
        "warehouse_id": row.warehouse_id,
        "threshold": row.threshold,
        "reorder_quantity": row.reorder_quantity,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _load_rule(session: Session, organization_id: str, rule_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {RULE_FIELDS} FROM reorder_rules WHERE organization_id = :oid AND id = :rid"),
        {"oid": organization_id, "rid": rule_id},
    ).first()
    if row is None:
        raise NotFoundError("reorder rule not found")
    return row


def _require_warehouse(session: Session, oid: str, warehouse_id: str) -> None:
    row = session.execute(
        text("SELECT id FROM warehouses WHERE organization_id = :oid AND id = :wid"),
        {"oid": oid, "wid": warehouse_id},
    ).first()
    if row is None:
        raise NotFoundError("warehouse not found")


def create_reorder_rule(
    session: Session,
    ctx: TenantContext,
    *,
    variant_id: str,
    warehouse_id: str,
    threshold: Decimal,
    reorder_quantity: Decimal,
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    _require_variant(session, oid, variant_id, {})
    _require_warehouse(session, oid, warehouse_id)
    try:
        row = session.execute(
            text(
                "INSERT INTO reorder_rules "
                "(organization_id, variant_id, warehouse_id, threshold, reorder_quantity) "
                "VALUES (:oid, :vid, :wid, :threshold, :qty) RETURNING id"
            ),
            {"oid": oid, "vid": variant_id, "wid": warehouse_id, "threshold": threshold, "qty": reorder_quantity},
        ).first()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError("a reorder rule already exists for this variant and warehouse") from exc
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="reorder_rule.created",
        entity_type="reorder_rule",
        entity_id=str(row.id),
        metadata={"variant_id": variant_id, "warehouse_id": warehouse_id},
    )
    return _rule_view(_load_rule(session, oid, str(row.id)))


def list_reorder_rules(
    session: Session,
    ctx: TenantContext,
    *,
    variant_id: str | None,
    warehouse_id: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["organization_id = :oid"]
    if variant_id:
        clauses.append("variant_id = :vid")
        params["vid"] = variant_id
    if warehouse_id:
        clauses.append("warehouse_id = :wid")
        params["wid"] = warehouse_id
    where = " AND ".join(clauses)
    total = session.execute(
        text(f"SELECT count(*) FROM reorder_rules WHERE {where}"), params
    ).scalar_one()
    rows = session.execute(
        text(
            f"SELECT {RULE_FIELDS} FROM reorder_rules WHERE {where} "
            "ORDER BY created_at, id LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return {"items": [_rule_view(row) for row in rows], "total": total, "limit": limit, "offset": offset}


def update_reorder_rule(
    session: Session,
    ctx: TenantContext,
    *,
    rule_id: str,
    threshold: Decimal | None,
    reorder_quantity: Decimal | None,
) -> dict[str, Any]:
    oid = str(ctx.organization_id)
    existing = _load_rule(session, oid, rule_id)
    if threshold is None and reorder_quantity is None:
        return _rule_view(existing)
    assignments = []
    params: dict[str, Any] = {"oid": oid, "rid": rule_id}
    if threshold is not None:
        assignments.append("threshold = :threshold")
        params["threshold"] = threshold
    if reorder_quantity is not None:
        assignments.append("reorder_quantity = :qty")
        params["qty"] = reorder_quantity
    session.execute(
        text(
            f"UPDATE reorder_rules SET {', '.join(assignments)}, updated_at = now() "
            "WHERE organization_id = :oid AND id = :rid"
        ),
        params,
    )
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="reorder_rule.updated",
        entity_type="reorder_rule",
        entity_id=rule_id,
        metadata={"threshold": str(threshold) if threshold is not None else None,
                  "reorder_quantity": str(reorder_quantity) if reorder_quantity is not None else None},
    )
    return _rule_view(_load_rule(session, oid, rule_id))


def delete_reorder_rule(session: Session, ctx: TenantContext, *, rule_id: str) -> None:
    oid = str(ctx.organization_id)
    row = session.execute(
        text("DELETE FROM reorder_rules WHERE organization_id = :oid AND id = :rid RETURNING id"),
        {"oid": oid, "rid": rule_id},
    ).first()
    if row is None:
        raise NotFoundError("reorder rule not found")
    write_audit(
        session,
        organization_id=oid,
        actor_id=str(ctx.user.id),
        action="reorder_rule.deleted",
        entity_type="reorder_rule",
        entity_id=rule_id,
    )
