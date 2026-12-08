"""catalog module service layer.

Standard tenant-scoped CRUD pattern (design §2.2.2.5) for categories,
attribute definitions, units, products/variants, parties and warehouses.
All queries run under the RLS tenant context established by the request
pipeline; organization_id filters are kept explicit as defense in depth.
"""
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from inventory_os.core.audit import write_audit
from inventory_os.core.errors import ConflictError, NotFoundError, ValidationError
from inventory_os.core.pagination import paginate
from inventory_os.core.tenant_context import TenantContext

MAX_CATEGORY_DEPTH = 50


def _like_pattern(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped.lower()}%"


def _paginate_rows(session: Session, base_sql: str, params: dict, limit: int, offset: int) -> dict:
    """Count + fetch with the stable (created_at, id) sort (D10)."""
    total = session.execute(text(f"SELECT count(*) FROM ({base_sql}) c"), params).scalar_one()
    rows = session.execute(
        text(f"{base_sql} ORDER BY created_at, id LIMIT :limit OFFSET :offset"),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return paginate(rows, total, limit, offset)


def _audit(session: Session, ctx: TenantContext, action: str, entity_type: str, entity_id: str, **metadata: Any) -> None:
    write_audit(
        session,
        organization_id=str(ctx.organization_id),
        actor_id=str(ctx.user.id),
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        metadata=metadata or None,
    )


def _unique_conflict(session: Session, exc: IntegrityError, message: str) -> None:
    session.rollback()
    raise ConflictError(message) from exc


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

CATEGORY_FIELDS = "id, name, parent_id, status, created_at, updated_at"


def _category_view(row: Any) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "parent_id": row.parent_id,
        "status": row.status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _load_category(session: Session, organization_id: str, category_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {CATEGORY_FIELDS} FROM categories WHERE organization_id = :oid AND id = :cid"),
        {"oid": organization_id, "cid": category_id},
    ).first()
    if row is None:
        raise NotFoundError("category not found")
    return row


def _assert_parent(session: Session, organization_id: str, parent_id: str | None) -> None:
    if parent_id is None:
        return
    row = session.execute(
        text("SELECT id, status FROM categories WHERE organization_id = :oid AND id = :cid"),
        {"oid": organization_id, "cid": parent_id},
    ).first()
    if row is None:
        raise NotFoundError("parent category not found")
    if row.status != "active":
        raise ConflictError("parent category is archived")


def _assert_no_cycle(session: Session, organization_id: str, category_id: str, new_parent_id: str | None) -> None:
    """Walk the ancestor chain of the candidate parent; a cycle would revisit
    the category being moved. The walk is depth-capped (data is acyclic by
    construction; the cap bounds the check unconditionally)."""
    current = new_parent_id
    for _ in range(MAX_CATEGORY_DEPTH):
        if current is None:
            return
        if current == category_id:
            raise ValidationError(
                "cannot move a category under its own descendant",
                details=[{"field": "parent_id", "message": "would create a cycle"}],
            )
        row = session.execute(
            text("SELECT parent_id FROM categories WHERE organization_id = :oid AND id = :cid"),
            {"oid": organization_id, "cid": current},
        ).first()
        if row is None:
            return
        current = str(row.parent_id) if row.parent_id is not None else None
    raise ValidationError(
        "category hierarchy is too deep",
        details=[{"field": "parent_id", "message": f"exceeds the maximum depth of {MAX_CATEGORY_DEPTH}"}],
    )


def create_category(session: Session, ctx: TenantContext, *, name: str, parent_id: str | None) -> dict:
    oid = str(ctx.organization_id)
    _assert_parent(session, oid, parent_id)
    try:
        row = session.execute(
            text(
                "INSERT INTO categories (organization_id, parent_id, name) "
                "VALUES (:oid, :parent, :name) RETURNING id, created_at, updated_at"
            ),
            {"oid": oid, "parent": parent_id, "name": name},
        ).first()
    except IntegrityError as exc:
        _unique_conflict(session, exc, "a sibling category with this name already exists")
    _audit(session, ctx, "category.created", "category", str(row.id), name=name)
    return _category_view(_load_category(session, oid, str(row.id)))


def list_categories(
    session: Session, ctx: TenantContext, *, q: str | None, status: str | None, limit: int, offset: int
) -> dict:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["organization_id = :oid"]
    if q:
        clauses.append("lower(name) LIKE :pattern ESCAPE '\\'")
        params["pattern"] = _like_pattern(q)
    if status:
        clauses.append("status = :status")
        params["status"] = status
    base_sql = f"SELECT {CATEGORY_FIELDS} FROM categories WHERE {' AND '.join(clauses)}"
    page = _paginate_rows(session, base_sql, params, limit, offset)
    page["items"] = [_category_view(row) for row in page["items"]]
    return page


def category_tree(session: Session, ctx: TenantContext) -> list[dict]:
    rows = session.execute(
        text(f"SELECT {CATEGORY_FIELDS} FROM categories WHERE organization_id = :oid"),
        {"oid": str(ctx.organization_id)},
    ).all()
    nodes = {str(row.id): {**_category_view(row), "children": []} for row in rows}
    roots: list[dict] = []
    for row in rows:
        node = nodes[str(row.id)]
        parent_key = str(row.parent_id) if row.parent_id is not None else None
        if parent_key is not None and parent_key in nodes:
            nodes[parent_key]["children"].append(node)
        else:
            roots.append(node)
    for node in nodes.values():
        node["children"].sort(key=lambda child: child["name"])
    roots.sort(key=lambda root: root["name"])
    return roots


def update_category(
    session: Session, ctx: TenantContext, category_id: str, *, name: str | None, parent_id: str | None, parent_provided: bool
) -> dict:
    oid = str(ctx.organization_id)
    _load_category(session, oid, category_id)
    updates: dict[str, Any] = {}
    if name is not None:
        updates["name"] = name
    if parent_provided:
        _assert_parent(session, oid, parent_id)
        _assert_no_cycle(session, oid, category_id, parent_id)
        updates["parent_id"] = parent_id
    if updates:
        assignments = ", ".join(f"{field} = :{field}" for field in updates)
        try:
            session.execute(
                text(f"UPDATE categories SET {assignments}, updated_at = now() WHERE id = :cid"),
                {**updates, "cid": category_id},
            )
        except IntegrityError as exc:
            _unique_conflict(session, exc, "a sibling category with this name already exists")
        _audit(session, ctx, "category.updated", "category", category_id, fields=sorted(updates))
    return _category_view(_load_category(session, oid, category_id))


def archive_category(session: Session, ctx: TenantContext, category_id: str) -> None:
    oid = str(ctx.organization_id)
    _load_category(session, oid, category_id)
    session.execute(
        text("UPDATE categories SET status = 'archived', updated_at = now() WHERE id = :cid"),
        {"cid": category_id},
    )
    _audit(session, ctx, "category.archived", "category", category_id)


# ---------------------------------------------------------------------------
# Attribute definitions
# ---------------------------------------------------------------------------

ATTRIBUTE_FIELDS = "id, category_id, key, label, data_type, required, options, status, created_at, updated_at"


def _attribute_view(row: Any) -> dict:
    return {
        "id": row.id,
        "category_id": row.category_id,
        "key": row.key,
        "label": row.label,
        "data_type": row.data_type,
        "required": row.required,
        "options": row.options,
        "status": row.status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _load_attribute(session: Session, organization_id: str, attribute_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {ATTRIBUTE_FIELDS} FROM attribute_definitions WHERE organization_id = :oid AND id = :aid"),
        {"oid": organization_id, "aid": attribute_id},
    ).first()
    if row is None:
        raise NotFoundError("attribute definition not found")
    return row


def _validate_options(data_type: str, options: list[str] | None) -> None:
    if data_type == "single_select":
        if not options:
            raise ValidationError(
                "options are required for single_select attributes",
                details=[{"field": "options", "message": "must be a non-empty list of strings"}],
            )
        if any(not isinstance(option, str) or not option for option in options):
            raise ValidationError(
                "options must be non-empty strings",
                details=[{"field": "options", "message": "entries must be non-empty strings"}],
            )


def create_attribute_definition(
    session: Session,
    ctx: TenantContext,
    *,
    category_id: str,
    key: str,
    label: str,
    data_type: str,
    required: bool,
    options: list[str] | None,
) -> dict:
    oid = str(ctx.organization_id)
    category = _load_category(session, oid, category_id)
    if category.status != "active":
        raise ConflictError("category is archived")
    _validate_options(data_type, options)
    try:
        row = session.execute(
            text(
                "INSERT INTO attribute_definitions "
                "(organization_id, category_id, key, label, data_type, required, options) "
                "VALUES (:oid, :cid, :key, :label, :data_type, :required, CAST(:options AS jsonb)) "
                "RETURNING id, created_at, updated_at"
            ),
            {
                "oid": oid,
                "cid": category_id,
                "key": key,
                "label": label,
                "data_type": data_type,
                "required": required,
                "options": json.dumps(options) if options is not None else None,
            },
        ).first()
    except IntegrityError as exc:
        _unique_conflict(session, exc, f"attribute '{key}' is already defined for this category")
    _audit(session, ctx, "attribute_definition.created", "attribute_definition", str(row.id), key=key)
    return _attribute_view(_load_attribute(session, oid, str(row.id)))


def list_attribute_definitions(
    session: Session, ctx: TenantContext, *, category_id: str | None, q: str | None, limit: int, offset: int
) -> dict:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["organization_id = :oid"]
    if category_id:
        clauses.append("category_id = :cid")
        params["cid"] = category_id
    if q:
        clauses.append("(lower(label) LIKE :pattern ESCAPE '\\' OR lower(key) LIKE :pattern ESCAPE '\\')")
        params["pattern"] = _like_pattern(q)
    base_sql = f"SELECT {ATTRIBUTE_FIELDS} FROM attribute_definitions WHERE {' AND '.join(clauses)}"
    page = _paginate_rows(session, base_sql, params, limit, offset)
    page["items"] = [_attribute_view(row) for row in page["items"]]
    return page


def update_attribute_definition(
    session: Session,
    ctx: TenantContext,
    attribute_id: str,
    *,
    label: str | None,
    required: bool | None,
    options: list[str] | None,
    options_provided: bool,
) -> dict:
    oid = str(ctx.organization_id)
    existing = _load_attribute(session, oid, attribute_id)
    updates: dict[str, Any] = {}
    if label is not None:
        updates["label"] = label
    if required is not None:
        updates["required"] = required
    if options_provided:
        _validate_options(existing.data_type, options)
        updates["options"] = json.dumps(options) if options is not None else None
    if updates:
        assignments = ", ".join(
            f"{field} = CAST(:{field} AS jsonb)" if field == "options" else f"{field} = :{field}"
            for field in updates
        )
        session.execute(
            text(f"UPDATE attribute_definitions SET {assignments}, updated_at = now() WHERE id = :aid"),
            {**updates, "aid": attribute_id},
        )
        _audit(session, ctx, "attribute_definition.updated", "attribute_definition", attribute_id, fields=sorted(updates))
    return _attribute_view(_load_attribute(session, oid, attribute_id))


def archive_attribute_definition(session: Session, ctx: TenantContext, attribute_id: str) -> None:
    oid = str(ctx.organization_id)
    _load_attribute(session, oid, attribute_id)
    session.execute(
        text("UPDATE attribute_definitions SET status = 'archived', updated_at = now() WHERE id = :aid"),
        {"aid": attribute_id},
    )
    _audit(session, ctx, "attribute_definition.archived", "attribute_definition", attribute_id)


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------

UNIT_FIELDS = "id, code, name, precision, created_at, updated_at"


def _unit_view(row: Any) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "precision": row.precision,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _load_unit(session: Session, organization_id: str, unit_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {UNIT_FIELDS} FROM units_of_measure WHERE organization_id = :oid AND id = :uid"),
        {"oid": organization_id, "uid": unit_id},
    ).first()
    if row is None:
        raise NotFoundError("unit not found")
    return row


def create_unit(session: Session, ctx: TenantContext, *, code: str, name: str, precision: int) -> dict:
    oid = str(ctx.organization_id)
    try:
        row = session.execute(
            text(
                "INSERT INTO units_of_measure (organization_id, code, name, precision) "
                "VALUES (:oid, :code, :name, :precision) RETURNING id, created_at, updated_at"
            ),
            {"oid": oid, "code": code, "name": name, "precision": precision},
        ).first()
    except IntegrityError as exc:
        _unique_conflict(session, exc, f"unit code '{code}' is already in use")
    _audit(session, ctx, "unit.created", "unit", str(row.id), code=code)
    return _unit_view(_load_unit(session, oid, str(row.id)))


def list_units(session: Session, ctx: TenantContext, *, q: str | None, limit: int, offset: int) -> dict:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["organization_id = :oid"]
    if q:
        clauses.append("(lower(code) LIKE :pattern ESCAPE '\\' OR lower(name) LIKE :pattern ESCAPE '\\')")
        params["pattern"] = _like_pattern(q)
    base_sql = f"SELECT {UNIT_FIELDS} FROM units_of_measure WHERE {' AND '.join(clauses)}"
    page = _paginate_rows(session, base_sql, params, limit, offset)
    page["items"] = [_unit_view(row) for row in page["items"]]
    return page


def update_unit(session: Session, ctx: TenantContext, unit_id: str, *, name: str | None, precision: int | None) -> dict:
    oid = str(ctx.organization_id)
    _load_unit(session, oid, unit_id)
    updates: dict[str, Any] = {}
    if name is not None:
        updates["name"] = name
    if precision is not None:
        updates["precision"] = precision
    if updates:
        assignments = ", ".join(f"{field} = :{field}" for field in updates)
        session.execute(
            text(f"UPDATE units_of_measure SET {assignments}, updated_at = now() WHERE id = :uid"),
            {**updates, "uid": unit_id},
        )
        _audit(session, ctx, "unit.updated", "unit", unit_id, fields=sorted(updates))
    return _unit_view(_load_unit(session, oid, unit_id))


# ---------------------------------------------------------------------------
# Attribute value validation (products)
# ---------------------------------------------------------------------------


def _validate_attributes(session: Session, organization_id: str, category_id: str, attributes: dict[str, Any]) -> None:
    """Validate product attributes against the category's active definitions:
    unknown keys -> 422, missing required -> 422, type/option mismatch -> 422
    with the attribute named (design §2.2.2.5)."""
    definitions = session.execute(
        text(
            "SELECT key, data_type, required, options FROM attribute_definitions "
            "WHERE organization_id = :oid AND category_id = :cid AND status = 'active'"
        ),
        {"oid": organization_id, "cid": category_id},
    ).all()
    by_key = {definition.key: definition for definition in definitions}

    for definition in definitions:
        if definition.required and definition.key not in attributes:
            raise ValidationError(
                f"attribute '{definition.key}' is required",
                details=[{"field": f"attributes.{definition.key}", "message": "is required"}],
            )
    for key, value in attributes.items():
        definition = by_key.get(key)
        if definition is None:
            raise ValidationError(
                f"unknown attribute '{key}'",
                details=[{"field": f"attributes.{key}", "message": "is not defined for this category"}],
            )
        field = f"attributes.{key}"
        if definition.data_type == "text":
            if not isinstance(value, str):
                raise ValidationError(f"attribute '{key}' must be text", details=[{"field": field, "message": "must be a string"}])
        elif definition.data_type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValidationError(f"attribute '{key}' must be a number", details=[{"field": field, "message": "must be a number"}])
        elif definition.data_type == "boolean":
            if not isinstance(value, bool):
                raise ValidationError(f"attribute '{key}' must be a boolean", details=[{"field": field, "message": "must be a boolean"}])
        elif definition.data_type == "single_select":
            allowed = definition.options or []
            if not isinstance(value, str) or value not in allowed:
                raise ValidationError(
                    f"attribute '{key}' must be one of the defined options",
                    details=[{"field": field, "message": f"must be one of {allowed}"}],
                )


# ---------------------------------------------------------------------------
# Products and variants
# ---------------------------------------------------------------------------

PRODUCT_FIELDS = "id, category_id, name, description, status, attributes, created_at, updated_at"
VARIANT_FIELDS = (
    "id, product_id, unit_id, sku, barcode, cost_price, sale_price, option_values, status, created_at, updated_at"
)


def _product_view(row: Any) -> dict:
    return {
        "id": row.id,
        "category_id": row.category_id,
        "name": row.name,
        "description": row.description,
        "status": row.status,
        "attributes": row.attributes,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _variant_view(row: Any) -> dict:
    return {
        "id": row.id,
        "product_id": row.product_id,
        "unit_id": row.unit_id,
        "sku": row.sku,
        "barcode": row.barcode,
        "cost_price": row.cost_price,
        "sale_price": row.sale_price,
        "option_values": row.option_values,
        "status": row.status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _load_product(session: Session, organization_id: str, product_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {PRODUCT_FIELDS} FROM products WHERE organization_id = :oid AND id = :pid"),
        {"oid": organization_id, "pid": product_id},
    ).first()
    if row is None:
        raise NotFoundError("product not found")
    return row


def _load_variant(session: Session, organization_id: str, variant_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {VARIANT_FIELDS} FROM product_variants WHERE organization_id = :oid AND id = :vid"),
        {"oid": organization_id, "vid": variant_id},
    ).first()
    if row is None:
        raise NotFoundError("variant not found")
    return row


def _assert_unit(session: Session, organization_id: str, unit_id: str) -> None:
    row = session.execute(
        text("SELECT id FROM units_of_measure WHERE organization_id = :oid AND id = :uid"),
        {"oid": organization_id, "uid": unit_id},
    ).first()
    if row is None:
        raise NotFoundError("unit not found")


def _insert_variant(
    session: Session,
    organization_id: str,
    product_id: str,
    *,
    sku: str,
    barcode: str | None,
    unit_id: str,
    cost_price: str,
    sale_price: str,
    option_values: dict[str, Any] | None,
) -> str:
    _assert_unit(session, organization_id, unit_id)
    try:
        row = session.execute(
            text(
                "INSERT INTO product_variants "
                "(organization_id, product_id, unit_id, sku, barcode, cost_price, sale_price, option_values) "
                "VALUES (:oid, :pid, :uid, :sku, :barcode, :cost, :sale, CAST(:options AS jsonb)) "
                "RETURNING id"
            ),
            {
                "oid": organization_id,
                "pid": product_id,
                "uid": unit_id,
                "sku": sku,
                "barcode": barcode,
                "cost": cost_price,
                "sale": sale_price,
                "options": json.dumps(option_values) if option_values is not None else None,
            },
        ).first()
    except IntegrityError as exc:
        _unique_conflict(session, exc, f"SKU '{sku}' is already in use")
    return str(row.id)


def create_product(
    session: Session,
    ctx: TenantContext,
    *,
    category_id: str,
    name: str,
    description: str | None,
    attributes: dict[str, Any],
    variants: list[dict[str, Any]],
) -> dict:
    oid = str(ctx.organization_id)
    category = _load_category(session, oid, category_id)
    if category.status != "active":
        raise ConflictError("category is archived")
    _validate_attributes(session, oid, category_id, attributes)
    try:
        row = session.execute(
            text(
                "INSERT INTO products (organization_id, category_id, name, description, attributes) "
                "VALUES (:oid, :cid, :name, :description, CAST(:attributes AS jsonb)) "
                "RETURNING id, created_at, updated_at"
            ),
            {
                "oid": oid,
                "cid": category_id,
                "name": name,
                "description": description,
                "attributes": json.dumps(attributes),
            },
        ).first()
    except IntegrityError as exc:
        _unique_conflict(session, exc, "product could not be created")
    product_id = str(row.id)
    for variant in variants:
        _insert_variant(
            session,
            oid,
            product_id,
            sku=variant["sku"],
            barcode=variant["barcode"],
            unit_id=variant["unit_id"],
            cost_price=variant["cost_price"],
            sale_price=variant["sale_price"],
            option_values=variant["option_values"],
        )
    _audit(session, ctx, "product.created", "product", product_id, name=name, variant_count=len(variants))
    return get_product(session, ctx, product_id)


def list_products(
    session: Session,
    ctx: TenantContext,
    *,
    q: str | None,
    category_id: str | None,
    status: str | None,
    limit: int,
    offset: int,
) -> dict:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["organization_id = :oid"]
    if category_id:
        clauses.append("category_id = :cid")
        params["cid"] = category_id
    if status:
        clauses.append("status = :status")
        params["status"] = status
    if q:
        clauses.append(
            "(lower(name) LIKE :pattern ESCAPE '\\' OR EXISTS ("
            "SELECT 1 FROM product_variants v WHERE v.product_id = products.id "
            "AND lower(v.sku) LIKE :pattern ESCAPE '\\'))"
        )
        params["pattern"] = _like_pattern(q)
    base_sql = f"SELECT {PRODUCT_FIELDS} FROM products WHERE {' AND '.join(clauses)}"
    page = _paginate_rows(session, base_sql, params, limit, offset)
    page["items"] = [_product_view(row) for row in page["items"]]
    return page


def get_product(session: Session, ctx: TenantContext, product_id: str) -> dict:
    oid = str(ctx.organization_id)
    product = _load_product(session, oid, product_id)
    variant_rows = session.execute(
        text(f"SELECT {VARIANT_FIELDS} FROM product_variants WHERE organization_id = :oid AND product_id = :pid"),
        {"oid": oid, "pid": product_id},
    ).all()
    view = _product_view(product)
    view["variants"] = [_variant_view(row) for row in variant_rows]
    return view


def update_product(
    session: Session,
    ctx: TenantContext,
    product_id: str,
    *,
    name: str | None,
    description: str | None,
    attributes: dict[str, Any] | None,
) -> dict:
    oid = str(ctx.organization_id)
    existing = _load_product(session, oid, product_id)
    updates: dict[str, Any] = {}
    if name is not None:
        updates["name"] = name
    if description is not None:
        updates["description"] = description
    if attributes is not None:
        _validate_attributes(session, oid, str(existing.category_id), attributes)
        updates["attributes"] = json.dumps(attributes)
    if updates:
        assignments = ", ".join(
            f"{field} = CAST(:{field} AS jsonb)" if field == "attributes" else f"{field} = :{field}"
            for field in updates
        )
        session.execute(
            text(f"UPDATE products SET {assignments}, updated_at = now() WHERE id = :pid"),
            {**updates, "pid": product_id},
        )
        _audit(session, ctx, "product.updated", "product", product_id, fields=sorted(updates))
    return get_product(session, ctx, product_id)


def archive_product(session: Session, ctx: TenantContext, product_id: str) -> None:
    oid = str(ctx.organization_id)
    _load_product(session, oid, product_id)
    session.execute(
        text("UPDATE products SET status = 'archived', updated_at = now() WHERE id = :pid"),
        {"pid": product_id},
    )
    _audit(session, ctx, "product.archived", "product", product_id)


def add_variant(session: Session, ctx: TenantContext, product_id: str, variant: dict[str, Any]) -> dict:
    oid = str(ctx.organization_id)
    product = _load_product(session, oid, product_id)
    if product.status != "active":
        raise ConflictError("product is archived")
    variant_id = _insert_variant(
        session,
        oid,
        product_id,
        sku=variant["sku"],
        barcode=variant["barcode"],
        unit_id=variant["unit_id"],
        cost_price=variant["cost_price"],
        sale_price=variant["sale_price"],
        option_values=variant["option_values"],
    )
    _audit(session, ctx, "variant.created", "variant", variant_id, sku=variant["sku"])
    return _variant_view(_load_variant(session, oid, variant_id))


def list_variants(session: Session, ctx: TenantContext, product_id: str) -> list[dict]:
    oid = str(ctx.organization_id)
    _load_product(session, oid, product_id)
    rows = session.execute(
        text(f"SELECT {VARIANT_FIELDS} FROM product_variants WHERE organization_id = :oid AND product_id = :pid"),
        {"oid": oid, "pid": product_id},
    ).all()
    return [_variant_view(row) for row in rows]


def update_variant(session: Session, ctx: TenantContext, variant_id: str, updates: dict[str, Any], provided: set[str]) -> dict:
    oid = str(ctx.organization_id)
    existing = _load_variant(session, oid, variant_id)
    applied: dict[str, Any] = {}
    if "sku" in provided and updates.get("sku") is not None:
        applied["sku"] = updates["sku"]
    if "barcode" in provided:
        applied["barcode"] = updates.get("barcode")
    if "unit_id" in provided and updates.get("unit_id") is not None:
        _assert_unit(session, oid, str(updates["unit_id"]))
        applied["unit_id"] = str(updates["unit_id"])
    if "cost_price" in provided and updates.get("cost_price") is not None:
        applied["cost_price"] = str(updates["cost_price"])
    if "sale_price" in provided and updates.get("sale_price") is not None:
        applied["sale_price"] = str(updates["sale_price"])
    if "option_values" in provided:
        applied["option_values"] = json.dumps(updates.get("option_values")) if updates.get("option_values") is not None else None
    if applied:
        assignments = ", ".join(
            f"{field} = CAST(:{field} AS jsonb)" if field == "option_values" else f"{field} = :{field}"
            for field in applied
        )
        try:
            session.execute(
                text(f"UPDATE product_variants SET {assignments}, updated_at = now() WHERE id = :vid"),
                {**applied, "vid": variant_id},
            )
        except IntegrityError as exc:
            _unique_conflict(session, exc, f"SKU '{applied.get('sku', existing.sku)}' is already in use")
        _audit(session, ctx, "variant.updated", "variant", variant_id, fields=sorted(applied))
    return _variant_view(_load_variant(session, oid, variant_id))


def archive_variant(session: Session, ctx: TenantContext, variant_id: str) -> None:
    oid = str(ctx.organization_id)
    variant = _load_variant(session, oid, variant_id)
    active_count = session.execute(
        text(
            "SELECT count(*) FROM product_variants "
            "WHERE organization_id = :oid AND product_id = :pid AND status = 'active'"
        ),
        {"oid": oid, "pid": str(variant.product_id)},
    ).scalar_one()
    if active_count <= 1:
        raise ConflictError("cannot archive the last active variant of a product")
    session.execute(
        text("UPDATE product_variants SET status = 'archived', updated_at = now() WHERE id = :vid"),
        {"vid": variant_id},
    )
    _audit(session, ctx, "variant.archived", "variant", variant_id)


# ---------------------------------------------------------------------------
# Variant <-> supplier links
# ---------------------------------------------------------------------------



def _link_view(row: Any) -> dict:
    return {
        "id": row.id,
        "variant_id": row.variant_id,
        "supplier_id": row.supplier_id,
        "supplier_name": row.supplier_name,
        "supplier_sku": row.supplier_sku,
        "lead_time_days": row.lead_time_days,
        "created_at": row.created_at,
    }


def list_variant_suppliers(session: Session, ctx: TenantContext, variant_id: str) -> list[dict]:
    oid = str(ctx.organization_id)
    _load_variant(session, oid, variant_id)
    rows = session.execute(
        text(
            "SELECT ps.id, ps.variant_id, ps.supplier_id, s.name AS supplier_name, "
            "ps.supplier_sku, ps.lead_time_days, ps.created_at "
            "FROM product_suppliers ps "
            "JOIN suppliers s ON s.id = ps.supplier_id AND s.organization_id = ps.organization_id "
            "WHERE ps.organization_id = :oid AND ps.variant_id = :vid ORDER BY ps.created_at, ps.id"
        ),
        {"oid": oid, "vid": variant_id},
    ).all()
    return [_link_view(row) for row in rows]


def link_variant_supplier(
    session: Session,
    ctx: TenantContext,
    variant_id: str,
    *,
    supplier_id: str,
    supplier_sku: str | None,
    lead_time_days: int | None,
) -> dict:
    oid = str(ctx.organization_id)
    _load_variant(session, oid, variant_id)
    supplier = session.execute(
        text("SELECT id FROM suppliers WHERE organization_id = :oid AND id = :sid"),
        {"oid": oid, "sid": supplier_id},
    ).first()
    if supplier is None:
        raise NotFoundError("supplier not found")
    try:
        row = session.execute(
            text(
                "INSERT INTO product_suppliers (organization_id, variant_id, supplier_id, supplier_sku, lead_time_days) "
                "VALUES (:oid, :vid, :sid, :sku, :lead) RETURNING id, created_at"
            ),
            {"oid": oid, "vid": variant_id, "sid": supplier_id, "sku": supplier_sku, "lead": lead_time_days},
        ).first()
    except IntegrityError as exc:
        _unique_conflict(session, exc, "this supplier is already linked to the variant")
    _audit(session, ctx, "variant.supplier_linked", "product_supplier", str(row.id), supplier_id=supplier_id)
    view = session.execute(
        text(
            "SELECT ps.id, ps.variant_id, ps.supplier_id, s.name AS supplier_name, ps.supplier_sku, ps.lead_time_days, ps.created_at "
            "FROM product_suppliers ps JOIN suppliers s ON s.id = ps.supplier_id AND s.organization_id = ps.organization_id "
            "WHERE ps.id = :lid"
        ),
        {"lid": str(row.id)},
    ).first()
    return _link_view(view)


def unlink_variant_supplier(session: Session, ctx: TenantContext, variant_id: str, supplier_id: str) -> None:
    oid = str(ctx.organization_id)
    _load_variant(session, oid, variant_id)
    deleted = session.execute(
        text("DELETE FROM product_suppliers WHERE organization_id = :oid AND variant_id = :vid AND supplier_id = :sid"),
        {"oid": oid, "vid": variant_id, "sid": supplier_id},
    ).rowcount
    if deleted == 0:
        raise NotFoundError("supplier link not found")
    _audit(session, ctx, "variant.supplier_unlinked", "variant", variant_id, supplier_id=supplier_id)


# ---------------------------------------------------------------------------
# Parties (suppliers, customers)
# ---------------------------------------------------------------------------

PARTY_FIELDS = "id, name, email, phone, address, status, created_at, updated_at"


def _party_view(row: Any) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "email": row.email,
        "phone": row.phone,
        "address": row.address,
        "status": row.status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _load_party(session: Session, table: str, organization_id: str, party_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {PARTY_FIELDS} FROM {table} WHERE organization_id = :oid AND id = :pid"),
        {"oid": organization_id, "pid": party_id},
    ).first()
    if row is None:
        raise NotFoundError(f"{table.rstrip('s')} not found")
    return row


def create_party(
    session: Session, ctx: TenantContext, table: str, *, name: str, email: str | None, phone: str | None, address: str | None
) -> dict:
    oid = str(ctx.organization_id)
    row = session.execute(
        text(
            f"INSERT INTO {table} (organization_id, name, email, phone, address) "
            "VALUES (:oid, :name, :email, :phone, :address) RETURNING id"
        ),
        {"oid": oid, "name": name, "email": email, "phone": phone, "address": address},
    ).first()
    entity = table.rstrip("s")
    _audit(session, ctx, f"{entity}.created", entity, str(row.id), name=name)
    return _party_view(_load_party(session, table, oid, str(row.id)))


def list_parties(
    session: Session, ctx: TenantContext, table: str, *, q: str | None, status: str | None, limit: int, offset: int
) -> dict:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["organization_id = :oid"]
    if q:
        clauses.append("lower(name) LIKE :pattern ESCAPE '\\'")
        params["pattern"] = _like_pattern(q)
    if status:
        clauses.append("status = :status")
        params["status"] = status
    base_sql = f"SELECT {PARTY_FIELDS} FROM {table} WHERE {' AND '.join(clauses)}"
    page = _paginate_rows(session, base_sql, params, limit, offset)
    page["items"] = [_party_view(row) for row in page["items"]]
    return page


def get_party(session: Session, ctx: TenantContext, table: str, party_id: str) -> dict:
    return _party_view(_load_party(session, table, str(ctx.organization_id), party_id))


def update_party(
    session: Session,
    ctx: TenantContext,
    table: str,
    party_id: str,
    updates: dict[str, Any],
    provided: set[str],
) -> dict:
    oid = str(ctx.organization_id)
    _load_party(session, table, oid, party_id)
    applied = {field: updates.get(field) for field in ("name", "email", "phone", "address") if field in provided}
    if applied:
        assignments = ", ".join(f"{field} = :{field}" for field in applied)
        session.execute(
            text(f"UPDATE {table} SET {assignments}, updated_at = now() WHERE id = :pid"),
            {**applied, "pid": party_id},
        )
        entity = table.rstrip("s")
        _audit(session, ctx, f"{entity}.updated", entity, party_id, fields=sorted(applied))
    return _party_view(_load_party(session, table, oid, party_id))


def archive_party(session: Session, ctx: TenantContext, table: str, party_id: str) -> None:
    oid = str(ctx.organization_id)
    _load_party(session, table, oid, party_id)
    session.execute(
        text(f"UPDATE {table} SET status = 'archived', updated_at = now() WHERE id = :pid"),
        {"pid": party_id},
    )
    entity = table.rstrip("s")
    _audit(session, ctx, f"{entity}.archived", entity, party_id)


# ---------------------------------------------------------------------------
# Warehouses
# ---------------------------------------------------------------------------

WAREHOUSE_FIELDS = "id, code, name, address, status, created_at, updated_at"


def _warehouse_view(row: Any) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "address": row.address,
        "status": row.status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _load_warehouse(session: Session, organization_id: str, warehouse_id: str) -> Any:
    row = session.execute(
        text(f"SELECT {WAREHOUSE_FIELDS} FROM warehouses WHERE organization_id = :oid AND id = :wid"),
        {"oid": organization_id, "wid": warehouse_id},
    ).first()
    if row is None:
        raise NotFoundError("warehouse not found")
    return row


def create_warehouse(session: Session, ctx: TenantContext, *, code: str, name: str, address: str | None) -> dict:
    oid = str(ctx.organization_id)
    try:
        row = session.execute(
            text(
                "INSERT INTO warehouses (organization_id, code, name, address) "
                "VALUES (:oid, :code, :name, :address) RETURNING id"
            ),
            {"oid": oid, "code": code, "name": name, "address": address},
        ).first()
    except IntegrityError as exc:
        _unique_conflict(session, exc, f"warehouse code '{code}' is already in use")
    _audit(session, ctx, "warehouse.created", "warehouse", str(row.id), code=code)
    return _warehouse_view(_load_warehouse(session, oid, str(row.id)))


def list_warehouses(
    session: Session, ctx: TenantContext, *, q: str | None, status: str | None, limit: int, offset: int
) -> dict:
    params: dict[str, Any] = {"oid": str(ctx.organization_id)}
    clauses = ["organization_id = :oid"]
    if q:
        clauses.append("(lower(code) LIKE :pattern ESCAPE '\\' OR lower(name) LIKE :pattern ESCAPE '\\')")
        params["pattern"] = _like_pattern(q)
    if status:
        clauses.append("status = :status")
        params["status"] = status
    base_sql = f"SELECT {WAREHOUSE_FIELDS} FROM warehouses WHERE {' AND '.join(clauses)}"
    page = _paginate_rows(session, base_sql, params, limit, offset)
    page["items"] = [_warehouse_view(row) for row in page["items"]]
    return page


def get_warehouse(session: Session, ctx: TenantContext, warehouse_id: str) -> dict:
    return _warehouse_view(_load_warehouse(session, str(ctx.organization_id), warehouse_id))


def update_warehouse(
    session: Session, ctx: TenantContext, warehouse_id: str, updates: dict[str, Any], provided: set[str]
) -> dict:
    oid = str(ctx.organization_id)
    _load_warehouse(session, oid, warehouse_id)
    applied = {field: updates.get(field) for field in ("code", "name", "address") if field in provided}
    if applied:
        assignments = ", ".join(f"{field} = :{field}" for field in applied)
        try:
            session.execute(
                text(f"UPDATE warehouses SET {assignments}, updated_at = now() WHERE id = :wid"),
                {**applied, "wid": warehouse_id},
            )
        except IntegrityError as exc:
            _unique_conflict(session, exc, f"warehouse code '{applied.get('code')}' is already in use")
        _audit(session, ctx, "warehouse.updated", "warehouse", warehouse_id, fields=sorted(applied))
    return _warehouse_view(_load_warehouse(session, oid, warehouse_id))


def archive_warehouse(session: Session, ctx: TenantContext, warehouse_id: str) -> None:
    oid = str(ctx.organization_id)
    _load_warehouse(session, oid, warehouse_id)
    session.execute(
        text("UPDATE warehouses SET status = 'archived', updated_at = now() WHERE id = :wid"),
        {"wid": warehouse_id},
    )
    _audit(session, ctx, "warehouse.archived", "warehouse", warehouse_id)
