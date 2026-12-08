"""purchasing module schema layer.

Quantities are positive decimal strings (scale <= 6, NUMERIC(18,6)); unit
costs are non-negative decimal strings (scale <= 4, NUMERIC(18,4), matching
catalog prices) captured as snapshots at order creation (spec §5.8.1(7)).
"""
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from inventory_os.core.decimals import DecimalString

MAX_LINES = 100
MAX_QUANTITY_SCALE = 6
MAX_COST_SCALE = 4


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_scale(value: Decimal, max_scale: int) -> Decimal:
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and -exponent > max_scale:
        raise ValueError(f"at most {max_scale} decimal places are allowed")
    return value


# --- Purchase orders (POST /purchase-orders) ---


class PurchaseOrderLineRequest(StrictModel):
    variant_id: UUID
    ordered_quantity: DecimalString = Field(gt=0)
    unit_cost: DecimalString = Field(ge=0)

    @field_validator("ordered_quantity")
    @classmethod
    def _quantity_scale(cls, value: Decimal) -> Decimal:
        return _check_scale(value, MAX_QUANTITY_SCALE)

    @field_validator("unit_cost")
    @classmethod
    def _cost_scale(cls, value: Decimal) -> Decimal:
        return _check_scale(value, MAX_COST_SCALE)


class PurchaseOrderCreateRequest(StrictModel):
    supplier_id: UUID
    reference: str | None = Field(default=None, max_length=200)
    lines: list[PurchaseOrderLineRequest] = Field(min_length=1, max_length=MAX_LINES)


class PurchaseOrderLineResponse(BaseModel):
    id: UUID
    variant_id: UUID
    sku: str
    ordered_quantity: DecimalString
    unit_cost: DecimalString
    received_quantity: DecimalString
    outstanding_quantity: DecimalString


class PurchaseOrderResponse(BaseModel):
    id: UUID
    supplier_id: UUID
    supplier_name: str
    status: str
    currency: str
    reference: str | None
    lines: list[PurchaseOrderLineResponse]
    created_at: datetime
    updated_at: datetime


class PurchaseOrderSummaryResponse(BaseModel):
    id: UUID
    supplier_id: UUID
    supplier_name: str
    status: str
    currency: str
    reference: str | None
    line_count: int
    created_at: datetime
    updated_at: datetime


# --- Goods receipts (POST /purchase-orders/{id}/receive) ---


class ReceiveLineRequest(StrictModel):
    variant_id: UUID
    quantity: DecimalString = Field(gt=0)

    @field_validator("quantity")
    @classmethod
    def _quantity_scale(cls, value: Decimal) -> Decimal:
        return _check_scale(value, MAX_QUANTITY_SCALE)


class ReceiveCreateRequest(StrictModel):
    warehouse_id: UUID
    lines: list[ReceiveLineRequest] = Field(min_length=1, max_length=MAX_LINES)


class ReceiptLineResult(BaseModel):
    variant_id: UUID
    quantity: DecimalString
    movement_id: UUID
    on_hand: DecimalString
    outstanding_quantity: DecimalString


class ReceiptResponse(BaseModel):
    id: UUID
    order_id: UUID
    warehouse_id: UUID
    order_status: str
    lines: list[ReceiptLineResult]
    created_at: datetime
