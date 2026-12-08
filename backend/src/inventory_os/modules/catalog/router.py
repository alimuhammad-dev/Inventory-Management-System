"""catalog module router.

Mounted directly under /api/v1 (no /catalog prefix) per the design route
table: /categories, /attribute-definitions, /units, /products, /variants,
/suppliers, /customers, /warehouses.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlmodel import Session

from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.tenant_context import TenantContext, require_permission
from inventory_os.dependencies import get_db_session
from inventory_os.modules.catalog import service
from inventory_os.modules.catalog.schemas import (
    AttributeDefinitionCreateRequest,
    AttributeDefinitionResponse,
    AttributeDefinitionUpdateRequest,
    CategoryCreateRequest,
    CategoryResponse,
    CategoryTreeNode,
    CategoryUpdateRequest,
    CustomerResponse,
    PartyCreateRequest,
    PartyUpdateRequest,
    ProductCreateRequest,
    ProductDetailResponse,
    ProductResponse,
    ProductUpdateRequest,
    SupplierResponse,
    UnitCreateRequest,
    UnitResponse,
    UnitUpdateRequest,
    VariantCreateRequest,
    VariantResponse,
    VariantSupplierCreateRequest,
    VariantSupplierResponse,
    VariantUpdateRequest,
    WarehouseCreateRequest,
    WarehouseResponse,
    WarehouseUpdateRequest,
)

router = APIRouter()


def _ctx(permission: str):
    return Depends(require_permission(permission))


# --- Categories ---


@router.post("/categories", response_model=CategoryResponse, status_code=status.HTTP_201_CREATED)
def create_category(
    payload: CategoryCreateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    parent = str(payload.parent_id) if payload.parent_id is not None else None
    return service.create_category(session, ctx, name=payload.name, parent_id=parent)


@router.get("/categories", response_model=Page[CategoryResponse])
def list_categories(
    q: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("catalog.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_categories(session, ctx, q=q, status=status_filter, limit=resolved_limit, offset=resolved_offset)


@router.get("/categories/tree", response_model=list[CategoryTreeNode])
def categories_tree(
    ctx: TenantContext = _ctx("catalog.read"),
    session: Session = Depends(get_db_session),
) -> list[dict]:
    return service.category_tree(session, ctx)


@router.patch("/categories/{category_id}", response_model=CategoryResponse)
def update_category(
    category_id: UUID,
    payload: CategoryUpdateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    parent = str(payload.parent_id) if payload.parent_id is not None else None
    return service.update_category(
        session,
        ctx,
        str(category_id),
        name=payload.name,
        parent_id=parent,
        parent_provided="parent_id" in payload.model_fields_set,
    )


@router.post("/categories/{category_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_category(
    category_id: UUID,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.archive_category(session, ctx, str(category_id))


# --- Attribute definitions ---


@router.post(
    "/attribute-definitions",
    response_model=AttributeDefinitionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_attribute_definition(
    payload: AttributeDefinitionCreateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_attribute_definition(
        session,
        ctx,
        category_id=str(payload.category_id),
        key=payload.key,
        label=payload.label,
        data_type=payload.data_type,
        required=payload.required,
        options=payload.options,
    )


@router.get("/attribute-definitions", response_model=Page[AttributeDefinitionResponse])
def list_attribute_definitions(
    category_id: UUID | None = None,
    q: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("catalog.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_attribute_definitions(
        session,
        ctx,
        category_id=str(category_id) if category_id is not None else None,
        q=q,
        limit=resolved_limit,
        offset=resolved_offset,
    )


@router.patch("/attribute-definitions/{attribute_id}", response_model=AttributeDefinitionResponse)
def update_attribute_definition(
    attribute_id: UUID,
    payload: AttributeDefinitionUpdateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_attribute_definition(
        session,
        ctx,
        str(attribute_id),
        label=payload.label,
        required=payload.required,
        options=payload.options,
        options_provided="options" in payload.model_fields_set,
    )


@router.post("/attribute-definitions/{attribute_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_attribute_definition(
    attribute_id: UUID,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.archive_attribute_definition(session, ctx, str(attribute_id))


# --- Units ---


@router.post("/units", response_model=UnitResponse, status_code=status.HTTP_201_CREATED)
def create_unit(
    payload: UnitCreateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_unit(session, ctx, code=payload.code, name=payload.name, precision=payload.precision)


@router.get("/units", response_model=Page[UnitResponse])
def list_units(
    q: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("catalog.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_units(session, ctx, q=q, limit=resolved_limit, offset=resolved_offset)


@router.patch("/units/{unit_id}", response_model=UnitResponse)
def update_unit(
    unit_id: UUID,
    payload: UnitUpdateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_unit(session, ctx, str(unit_id), name=payload.name, precision=payload.precision)


# --- Products ---


@router.post("/products", response_model=ProductDetailResponse, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    variants = [
        {
            "sku": variant.sku,
            "barcode": variant.barcode,
            "unit_id": str(variant.unit_id),
            "cost_price": str(variant.cost_price),
            "sale_price": str(variant.sale_price),
            "option_values": variant.option_values,
        }
        for variant in payload.variants
    ]
    return service.create_product(
        session,
        ctx,
        category_id=str(payload.category_id),
        name=payload.name,
        description=payload.description,
        attributes=payload.attributes,
        variants=variants,
    )


@router.get("/products", response_model=Page[ProductResponse])
def list_products(
    q: str | None = None,
    category_id: UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("catalog.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_products(
        session,
        ctx,
        q=q,
        category_id=str(category_id) if category_id is not None else None,
        status=status_filter,
        limit=resolved_limit,
        offset=resolved_offset,
    )


@router.get("/products/{product_id}", response_model=ProductDetailResponse)
def get_product(
    product_id: UUID,
    ctx: TenantContext = _ctx("catalog.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_product(session, ctx, str(product_id))


@router.patch("/products/{product_id}", response_model=ProductDetailResponse)
def update_product(
    product_id: UUID,
    payload: ProductUpdateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_product(
        session,
        ctx,
        str(product_id),
        name=payload.name,
        description=payload.description,
        attributes=payload.attributes,
    )


@router.post("/products/{product_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_product(
    product_id: UUID,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.archive_product(session, ctx, str(product_id))


@router.post("/products/{product_id}/variants", response_model=VariantResponse, status_code=status.HTTP_201_CREATED)
def add_variant(
    product_id: UUID,
    payload: VariantCreateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.add_variant(
        session,
        ctx,
        str(product_id),
        {
            "sku": payload.sku,
            "barcode": payload.barcode,
            "unit_id": str(payload.unit_id),
            "cost_price": str(payload.cost_price),
            "sale_price": str(payload.sale_price),
            "option_values": payload.option_values,
        },
    )


@router.get("/products/{product_id}/variants", response_model=list[VariantResponse])
def list_variants(
    product_id: UUID,
    ctx: TenantContext = _ctx("catalog.read"),
    session: Session = Depends(get_db_session),
) -> list[dict]:
    return service.list_variants(session, ctx, str(product_id))


# --- Variants ---


@router.patch("/variants/{variant_id}", response_model=VariantResponse)
def update_variant(
    variant_id: UUID,
    payload: VariantUpdateRequest,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    updates = {
        "sku": payload.sku,
        "barcode": payload.barcode,
        "unit_id": str(payload.unit_id) if payload.unit_id is not None else None,
        "cost_price": str(payload.cost_price) if payload.cost_price is not None else None,
        "sale_price": str(payload.sale_price) if payload.sale_price is not None else None,
        "option_values": payload.option_values,
    }
    return service.update_variant(session, ctx, str(variant_id), updates, payload.model_fields_set)


@router.post("/variants/{variant_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_variant(
    variant_id: UUID,
    ctx: TenantContext = _ctx("catalog.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.archive_variant(session, ctx, str(variant_id))


@router.get("/variants/{variant_id}/suppliers", response_model=list[VariantSupplierResponse])
def list_variant_suppliers(
    variant_id: UUID,
    ctx: TenantContext = _ctx("parties.read"),
    session: Session = Depends(get_db_session),
) -> list[dict]:
    return service.list_variant_suppliers(session, ctx, str(variant_id))


@router.post(
    "/variants/{variant_id}/suppliers",
    response_model=VariantSupplierResponse,
    status_code=status.HTTP_201_CREATED,
)
def link_variant_supplier(
    variant_id: UUID,
    payload: VariantSupplierCreateRequest,
    ctx: TenantContext = _ctx("suppliers.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.link_variant_supplier(
        session,
        ctx,
        str(variant_id),
        supplier_id=str(payload.supplier_id),
        supplier_sku=payload.supplier_sku,
        lead_time_days=payload.lead_time_days,
    )


@router.delete("/variants/{variant_id}/suppliers/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_variant_supplier(
    variant_id: UUID,
    supplier_id: UUID,
    ctx: TenantContext = _ctx("suppliers.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.unlink_variant_supplier(session, ctx, str(variant_id), str(supplier_id))


# --- Suppliers ---


@router.post("/suppliers", response_model=SupplierResponse, status_code=status.HTTP_201_CREATED)
def create_supplier(
    payload: PartyCreateRequest,
    ctx: TenantContext = _ctx("suppliers.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_party(
        session, ctx, "suppliers", name=payload.name, email=payload.email, phone=payload.phone, address=payload.address
    )


@router.get("/suppliers", response_model=Page[SupplierResponse])
def list_suppliers(
    q: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("parties.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_parties(
        session, ctx, "suppliers", q=q, status=status_filter, limit=resolved_limit, offset=resolved_offset
    )


@router.get("/suppliers/{supplier_id}", response_model=SupplierResponse)
def get_supplier(
    supplier_id: UUID,
    ctx: TenantContext = _ctx("parties.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_party(session, ctx, "suppliers", str(supplier_id))


@router.patch("/suppliers/{supplier_id}", response_model=SupplierResponse)
def update_supplier(
    supplier_id: UUID,
    payload: PartyUpdateRequest,
    ctx: TenantContext = _ctx("suppliers.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_party(session, ctx, "suppliers", str(supplier_id), payload.model_dump(), payload.model_fields_set)


@router.post("/suppliers/{supplier_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_supplier(
    supplier_id: UUID,
    ctx: TenantContext = _ctx("suppliers.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.archive_party(session, ctx, "suppliers", str(supplier_id))


# --- Customers ---


@router.post("/customers", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: PartyCreateRequest,
    ctx: TenantContext = _ctx("customers.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_party(
        session, ctx, "customers", name=payload.name, email=payload.email, phone=payload.phone, address=payload.address
    )


@router.get("/customers", response_model=Page[CustomerResponse])
def list_customers(
    q: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("parties.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_parties(
        session, ctx, "customers", q=q, status=status_filter, limit=resolved_limit, offset=resolved_offset
    )


@router.get("/customers/{customer_id}", response_model=CustomerResponse)
def get_customer(
    customer_id: UUID,
    ctx: TenantContext = _ctx("parties.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_party(session, ctx, "customers", str(customer_id))


@router.patch("/customers/{customer_id}", response_model=CustomerResponse)
def update_customer(
    customer_id: UUID,
    payload: PartyUpdateRequest,
    ctx: TenantContext = _ctx("customers.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_party(session, ctx, "customers", str(customer_id), payload.model_dump(), payload.model_fields_set)


@router.post("/customers/{customer_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_customer(
    customer_id: UUID,
    ctx: TenantContext = _ctx("customers.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.archive_party(session, ctx, "customers", str(customer_id))


# --- Warehouses ---


@router.post("/warehouses", response_model=WarehouseResponse, status_code=status.HTTP_201_CREATED)
def create_warehouse(
    payload: WarehouseCreateRequest,
    ctx: TenantContext = _ctx("warehouses.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.create_warehouse(session, ctx, code=payload.code, name=payload.name, address=payload.address)


@router.get("/warehouses", response_model=Page[WarehouseResponse])
def list_warehouses(
    q: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("warehouses.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_warehouses(
        session, ctx, q=q, status=status_filter, limit=resolved_limit, offset=resolved_offset
    )


@router.get("/warehouses/{warehouse_id}", response_model=WarehouseResponse)
def get_warehouse(
    warehouse_id: UUID,
    ctx: TenantContext = _ctx("warehouses.read"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_warehouse(session, ctx, str(warehouse_id))


@router.patch("/warehouses/{warehouse_id}", response_model=WarehouseResponse)
def update_warehouse(
    warehouse_id: UUID,
    payload: WarehouseUpdateRequest,
    ctx: TenantContext = _ctx("warehouses.write"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.update_warehouse(session, ctx, str(warehouse_id), payload.model_dump(), payload.model_fields_set)


@router.post("/warehouses/{warehouse_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_warehouse(
    warehouse_id: UUID,
    ctx: TenantContext = _ctx("warehouses.write"),
    session: Session = Depends(get_db_session),
) -> None:
    service.archive_warehouse(session, ctx, str(warehouse_id))
