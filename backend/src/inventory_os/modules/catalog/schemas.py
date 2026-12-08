"""catalog module schema layer.

Every request model forbids unknown fields (PATCH unknown fields -> 422) and
excludes organization_id/role fields entirely (mass-assignment prevention).
Money values are decimal strings on the wire (D8).
"""
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from inventory_os.core.decimals import DecimalString

DATA_TYPES = ("text", "number", "boolean", "single_select")
DATA_TYPE_PATTERN = "^(text|number|boolean|single_select)$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Categories ---


class CategoryCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    parent_id: UUID | None = None


class CategoryUpdateRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_id: UUID | None = None  # explicit null moves the category to the root


class CategoryResponse(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None
    status: str
    created_at: datetime
    updated_at: datetime


class CategoryTreeNode(CategoryResponse):
    children: list["CategoryTreeNode"] = []


# --- Attribute definitions ---


class AttributeDefinitionCreateRequest(StrictModel):
    category_id: UUID
    key: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(_[a-z0-9]+)*$")
    label: str = Field(min_length=1, max_length=200)
    data_type: str = Field(pattern=DATA_TYPE_PATTERN)
    required: bool = False
    options: list[str] | None = None


class AttributeDefinitionUpdateRequest(StrictModel):
    label: str | None = Field(default=None, min_length=1, max_length=200)
    required: bool | None = None
    options: list[str] | None = None


class AttributeDefinitionResponse(BaseModel):
    id: UUID
    category_id: UUID
    key: str
    label: str
    data_type: str
    required: bool
    options: list[str] | None
    status: str
    created_at: datetime
    updated_at: datetime


# --- Units ---


class UnitCreateRequest(StrictModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=100)
    precision: int = Field(ge=0, le=6)


class UnitUpdateRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    precision: int | None = Field(default=None, ge=0, le=6)


class UnitResponse(BaseModel):
    id: UUID
    code: str
    name: str
    precision: int
    created_at: datetime
    updated_at: datetime


# --- Products and variants ---


class VariantCreateRequest(StrictModel):
    sku: str = Field(min_length=1, max_length=100)
    barcode: str | None = Field(default=None, max_length=100)
    unit_id: UUID
    cost_price: DecimalString = Field(ge=0)
    sale_price: DecimalString = Field(ge=0)
    option_values: dict[str, Any] | None = None


class VariantUpdateRequest(StrictModel):
    sku: str | None = Field(default=None, min_length=1, max_length=100)
    barcode: str | None = Field(default=None, max_length=100)
    unit_id: UUID | None = None
    cost_price: DecimalString | None = Field(default=None, ge=0)
    sale_price: DecimalString | None = Field(default=None, ge=0)
    option_values: dict[str, Any] | None = None


class VariantResponse(BaseModel):
    id: UUID
    product_id: UUID
    unit_id: UUID
    sku: str
    barcode: str | None
    cost_price: DecimalString
    sale_price: DecimalString
    option_values: dict[str, Any] | None
    status: str
    created_at: datetime
    updated_at: datetime


class ProductCreateRequest(StrictModel):
    category_id: UUID
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    attributes: dict[str, Any] = Field(default_factory=dict)
    variants: list[VariantCreateRequest] = Field(min_length=1)


class ProductUpdateRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    attributes: dict[str, Any] | None = None


class ProductResponse(BaseModel):
    id: UUID
    category_id: UUID
    name: str
    description: str | None
    status: str
    attributes: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ProductDetailResponse(ProductResponse):
    variants: list[VariantResponse]


# --- Parties (suppliers, customers) ---


class PartyCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=500)


class PartyUpdateRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=500)


class SupplierResponse(BaseModel):
    id: UUID
    name: str
    email: str | None
    phone: str | None
    address: str | None
    status: str
    created_at: datetime
    updated_at: datetime


class CustomerResponse(SupplierResponse):
    pass


# --- Variant <-> supplier links ---


class VariantSupplierCreateRequest(StrictModel):
    supplier_id: UUID
    supplier_sku: str | None = Field(default=None, max_length=100)
    lead_time_days: int | None = Field(default=None, ge=0)


class VariantSupplierResponse(BaseModel):
    id: UUID
    variant_id: UUID
    supplier_id: UUID
    supplier_name: str
    supplier_sku: str | None
    lead_time_days: int | None
    created_at: datetime


# --- Warehouses ---


class WarehouseCreateRequest(StrictModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    address: str | None = Field(default=None, max_length=500)


class WarehouseUpdateRequest(StrictModel):
    code: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    address: str | None = Field(default=None, max_length=500)


class WarehouseResponse(BaseModel):
    id: UUID
    code: str
    name: str
    address: str | None
    status: str
    created_at: datetime
    updated_at: datetime
