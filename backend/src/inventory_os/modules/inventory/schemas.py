"""inventory module schema layer.

Quantities are signed/non-zero decimal strings for adjustments and positive
decimal strings for transfer lines (design §2.2.2.6); scale is capped at 6
decimal places to match NUMERIC(18,6) storage exactly (no rounding drift).
"""
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from inventory_os.core.decimals import DecimalString

MAX_LINES = 100
MAX_QUANTITY_SCALE = 6


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_scale(value: Decimal) -> Decimal:
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and -exponent > MAX_QUANTITY_SCALE:
        raise ValueError(f"at most {MAX_QUANTITY_SCALE} decimal places are allowed")
    return value


# --- Adjustments (POST /inventory/adjustments) ---


class AdjustmentLineRequest(StrictModel):
    variant_id: UUID
    warehouse_id: UUID
    quantity: DecimalString

    @field_validator("quantity")
    @classmethod
    def _quantity_nonzero(cls, value: Decimal) -> Decimal:
        _check_scale(value)
        if value == 0:
            raise ValueError("quantity must be non-zero")
        return value


class AdjustmentCreateRequest(StrictModel):
    reason: str = Field(min_length=1, max_length=500)
    reference: str | None = Field(default=None, max_length=200)
    lines: list[AdjustmentLineRequest] = Field(min_length=1, max_length=MAX_LINES)


class AdjustmentLineResult(BaseModel):
    variant_id: UUID
    warehouse_id: UUID
    quantity: DecimalString
    movement_id: UUID
    on_hand: DecimalString


class AdjustmentResponse(BaseModel):
    id: UUID
    reason: str
    reference: str | None
    status: str
    lines: list[AdjustmentLineResult]
    created_at: datetime


# --- Transfers (POST /inventory/transfers) ---


class TransferLineRequest(StrictModel):
    variant_id: UUID
    quantity: DecimalString = Field(gt=0)

    @field_validator("quantity")
    @classmethod
    def _quantity_scale(cls, value: Decimal) -> Decimal:
        return _check_scale(value)


class TransferCreateRequest(StrictModel):
    source_warehouse_id: UUID
    destination_warehouse_id: UUID
    lines: list[TransferLineRequest] = Field(min_length=1, max_length=MAX_LINES)


class TransferLineResult(BaseModel):
    variant_id: UUID
    quantity: DecimalString
    out_movement_id: UUID
    in_movement_id: UUID
    source_on_hand: DecimalString
    destination_on_hand: DecimalString


class TransferResponse(BaseModel):
    id: UUID
    source_warehouse_id: UUID
    destination_warehouse_id: UUID
    status: str
    lines: list[TransferLineResult]
    created_at: datetime

# --- Levels (GET /inventory/levels) ---


class ReorderRuleResponse(BaseModel):
    id: UUID
    variant_id: UUID
    warehouse_id: UUID
    threshold: DecimalString
    reorder_quantity: DecimalString
    created_at: datetime
    updated_at: datetime


class InventoryLevelResponse(BaseModel):
    id: UUID
    variant_id: UUID
    sku: str
    product_id: UUID
    product_name: str
    warehouse_id: UUID
    warehouse_code: str
    warehouse_name: str
    on_hand: DecimalString
    unit_code: str
    reorder_rule: ReorderRuleResponse | None


# --- Movements (GET /inventory/movements) ---


class StockMovementResponse(BaseModel):
    id: UUID
    variant_id: UUID
    sku: str
    warehouse_id: UUID
    warehouse_code: str
    quantity: DecimalString
    type: str
    reference_type: str
    reference_id: UUID | None
    actor_id: UUID | None
    occurred_at: datetime


# --- Reorder rules (top-level /reorder-rules) ---


class ReorderRuleCreateRequest(StrictModel):
    variant_id: UUID
    warehouse_id: UUID
    threshold: DecimalString = Field(ge=0)
    reorder_quantity: DecimalString = Field(gt=0)

    @field_validator("threshold", "reorder_quantity")
    @classmethod
    def _scale(cls, value: Decimal) -> Decimal:
        return _check_scale(value)


class ReorderRuleUpdateRequest(StrictModel):
    threshold: DecimalString | None = Field(default=None, ge=0)
    reorder_quantity: DecimalString | None = Field(default=None, gt=0)

    @field_validator("threshold", "reorder_quantity")
    @classmethod
    def _scale(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _check_scale(value)
