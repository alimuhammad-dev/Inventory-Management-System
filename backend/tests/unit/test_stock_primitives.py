"""Unit tests for the stock primitive's pure helpers (tasks 4.2 verify).

Lock ordering and fingerprint/conflict discrimination are the two pieces of
StockService.apply that are testable without a database.
"""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from inventory_os.core.errors import ValidationError
from inventory_os.modules.inventory.service import (
    MovementSpec,
    _is_idempotency_conflict,
    aggregate_deltas,
    deterministic_pairs,
    require_idempotency_key,
)


def spec(variant: str, warehouse: str, quantity: str) -> MovementSpec:
    return MovementSpec(
        variant_id=variant,
        warehouse_id=warehouse,
        quantity=Decimal(quantity),
        type="adjustment",
        reference_type="adjustment",
        reference_id=None,
    )


class TestAggregateDeltas:
    def test_sums_per_pair(self) -> None:
        deltas = aggregate_deltas(
            [spec("v1", "w1", "5"), spec("v1", "w1", "-2"), spec("v1", "w2", "3"), spec("v2", "w1", "1.5")]
        )
        assert deltas == {
            ("v1", "w1"): Decimal("3"),
            ("v1", "w2"): Decimal("3"),
            ("v2", "w1"): Decimal("1.5"),
        }

    def test_transfer_pairing_nets_to_zero(self) -> None:
        """A transfer's out/in specs for the same pair cancel in aggregation."""
        deltas = aggregate_deltas([spec("v1", "w1", "-4"), spec("v1", "w1", "4")])
        assert deltas == {("v1", "w1"): Decimal(0)}


class TestDeterministicPairs:
    def test_sorted_total_order_regardless_of_input(self) -> None:
        pairs = deterministic_pairs(
            {("v2", "w1"): Decimal(1), ("v1", "w2"): Decimal(1), ("v1", "w1"): Decimal(1)}
        )
        assert pairs == [("v1", "w1"), ("v1", "w2"), ("v2", "w1")]

    def test_single_pair(self) -> None:
        assert deterministic_pairs({("v", "w"): Decimal(-1)}) == [("v", "w")]


class TestRequireIdempotencyKey:
    def test_missing_or_blank_rejected(self) -> None:
        for value in (None, "", "   "):
            with pytest.raises(ValidationError):
                require_idempotency_key(value)

    def test_strips_whitespace(self) -> None:
        assert require_idempotency_key("  abc-123  ") == "abc-123"

    def test_too_long_rejected(self) -> None:
        with pytest.raises(ValidationError):
            require_idempotency_key("x" * 201)


class TestIdempotencyConflictDiscrimination:
    def test_only_the_tenant_key_constraint_matches(self) -> None:
        def exc(sqlstate: str, constraint: str):
            return SimpleNamespace(orig=SimpleNamespace(sqlstate=sqlstate, diag=SimpleNamespace(constraint_name=constraint)))

        key_constraint = "idempotency_keys_organization_id_scope_key_key"
        assert _is_idempotency_conflict(exc("23505", key_constraint))
        # Different constraint (e.g. a balance CHECK) is not an idempotency replay.
        assert not _is_idempotency_conflict(exc("23505", "inventory_levels_on_hand_check"))
        # Different sqlstate (e.g. FK violation) is not.
        assert not _is_idempotency_conflict(exc("23503", key_constraint))
        # Missing diagnostics entirely is not.
        assert not _is_idempotency_conflict(SimpleNamespace(orig=SimpleNamespace()))