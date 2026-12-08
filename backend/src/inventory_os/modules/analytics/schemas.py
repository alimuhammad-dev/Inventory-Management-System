"""analytics module schema layer.

Read-only dashboard aggregations (design §2.2.2.9). On-hand keeps the 6dp
quantity scale; estimated stock value uses the 4dp money scale and is always
labeled an estimate (spec §5.10.1(3)) — never accounting-grade COGS. The
level/movement views reuse the inventory module's published shapes.
"""
from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel

from inventory_os.core.decimals import DecimalString
from inventory_os.modules.inventory.schemas import InventoryLevelResponse, StockMovementResponse


class OnHandByUnit(BaseModel):
    """On-hand summed per unit of measure — never across units (spec §5.10.1(2))."""

    unit_code: str
    total_on_hand: DecimalString


class EstimatedStockValue(BaseModel):
    amount: DecimalString
    currency: str
    label: str = "estimate"


class MovementTrendPoint(BaseModel):
    date: date
    inbound: DecimalString
    outbound: DecimalString


class WarehouseBreakdownItem(BaseModel):
    warehouse_id: UUID
    code: str
    sku_count_with_stock: int
    on_hand_by_unit: list[OnHandByUnit]
    estimated_value: DecimalString


class DashboardSummaryResponse(BaseModel):
    total_active_skus: int
    on_hand_by_unit: list[OnHandByUnit]
    estimated_stock_value: EstimatedStockValue
    low_stock_count: int
    out_of_stock_count: int
    movement_trend: list[MovementTrendPoint]
    recent_movements: list[StockMovementResponse]
    warehouse_breakdown: list[WarehouseBreakdownItem]


class StockMovementTrendResponse(BaseModel):
    from_time: datetime
    to_time: datetime
    granularity: str
    points: list[MovementTrendPoint]


__all__ = [
    "DashboardSummaryResponse",
    "EstimatedStockValue",
    "InventoryLevelResponse",
    "MovementTrendPoint",
    "OnHandByUnit",
    "StockMovementResponse",
    "StockMovementTrendResponse",
    "WarehouseBreakdownItem",
]
