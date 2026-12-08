"""imports module service layer.

CSV product import (design §2.2.2.10, lifecycle §2.1.3.4, spec §5.11):

- preview parses and validates the uploaded CSV fully, persists ONLY the
  import job and its per-row results (never catalog rows) and returns the
  per-row outcomes with spreadsheet-style row numbers (header = row 1).
- commit applies all preview-valid rows in ONE transaction (D3) with
  commit-time re-validation: preview-invalid rows are skipped, rows that
  became invalid since preview (e.g. a SKU created after preview) are
  counted failed, and any unexpected error rolls the entire commit back
  and marks the job failed.

The commit path deliberately avoids the catalog module's create/update
helpers: their IntegrityError handling calls session.rollback(), which
would destroy the single commit transaction. The same INSERT/UPDATE
statements are issued here inside per-row SAVEPOINTs instead. Attribute
validation mirrors catalog.service._validate_attributes in memory
(definitions are preloaded once per run) so a 5,000-row preview does not
issue per-row definition queries.
"""
import csv
import io
import json
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlmodel import Session

from inventory_os.config import get_settings
from inventory_os.core.audit import write_audit
from inventory_os.core.errors import (
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    ValidationError,
)
from inventory_os.core.pagination import paginate
from inventory_os.core.tenant_context import TenantContext, set_tenant_context, set_user_context
from inventory_os.modules.catalog.service import MAX_CATEGORY_DEPTH

REQUIRED_COLUMNS = ("sku", "product_name", "category_path", "unit_code", "cost_price", "sale_price")
OPTIONAL_COLUMNS = ("barcode", "description")
ATTR_PREFIX = "attr:"
HEADER_ROW_NUMBER = 1  # spreadsheet-style numbering: data rows start at 2
MAX_SKU_LENGTH = 100  # mirrors catalog VariantCreateRequest
MAX_NAME_LENGTH = 200  # mirrors ProductCreateRequest
MAX_BARCODE_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 2000
MAX_PRICE = Decimal(10) ** 14  # numeric(18,4) prices: at most 14 integer digits
EXECUTABLE_MAGICS = (b"MZ", b"\x7fELF", b"#!")

JOB_SUMMARY_FIELDS = "id, filename, status, total_rows, counts, actor_id, created_at, updated_at, committed_at"
JOB_DETAIL_FIELDS = f"{JOB_SUMMARY_FIELDS}, validation_results"
JOB_COMMIT_FIELDS = "id, filename, status, total_rows, rows_data"

_JSONB_FIELDS = ("counts", "validation_results", "rows_data")


def _row_error(code: str, message: str, field: str | None = None) -> dict:
    return {"code": code, "message": message, "field": field}


# ---------------------------------------------------------------------------
# CSV parsing and file-level gates
# ---------------------------------------------------------------------------


def _looks_executable(content: bytes) -> bool:
    """Reject binary/executable payloads (spec §5.11.1(4)): NUL bytes or
    known executable magics in the first 8 KiB."""
    head = content[:8192]
    if b"\x00" in head:
        return True
    return any(head.startswith(magic) for magic in EXECUTABLE_MAGICS)


def _decode_and_parse(content: bytes) -> list[tuple[int, dict[str, str]]]:
    """Decode UTF-8 (BOM-tolerant) and parse the CSV.

    Returns spreadsheet-numbered (row_number, cells) pairs; the header row
    is validated here (required columns present, no unknown columns).
    Blank lines are skipped.
    """
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError("file must be UTF-8 encoded CSV", code="unsupported_file_type") from exc
    try:
        records = [record for record in csv.reader(io.StringIO(decoded, newline=""), strict=True) if record]
    except csv.Error as exc:
        raise ValidationError("file is not valid CSV", code="invalid_csv") from exc
    if not records:
        raise ValidationError(
            "file has no header row",
            code="invalid_header",
            details=[{"field": "file", "message": "a header row is required"}],
        )
    header = [cell.strip() for cell in records[0]]
    missing = [column for column in REQUIRED_COLUMNS if column not in header]
    if missing:
        raise ValidationError(
            f"missing required column(s): {', '.join(missing)}",
            code="invalid_header",
            details=[{"field": column, "message": "required column is missing"} for column in missing],
        )
    unknown = [
        column
        for column in header
        if column not in REQUIRED_COLUMNS and column not in OPTIONAL_COLUMNS and not column.startswith(ATTR_PREFIX)
    ]
    if unknown:
        raise ValidationError(
            f"unknown column(s): {', '.join(unknown)}",
            code="invalid_header",
            details=[{"field": column, "message": "unknown column"} for column in unknown],
        )
    rows: list[tuple[int, dict[str, str]]] = []
    for offset, record in enumerate(records[1:]):
        cells = {
            column: (record[index].strip() if index < len(record) else "")
            for index, column in enumerate(header)
        }
        rows.append((HEADER_ROW_NUMBER + 1 + offset, cells))
    return rows


def _parse_price(raw: str, field: str, errors: list[dict]) -> str | None:
    """Parse a decimal price cell; None (with a row error) on failure."""
    if not raw:
        errors.append(_row_error("required_field_missing", f"{field} is required", field))
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        errors.append(_row_error("invalid_decimal", f"{field} must be a decimal number", field))
        return None
    if not value.is_finite():
        errors.append(_row_error("invalid_decimal", f"{field} must be a finite decimal number", field))
        return None
    if value < 0:
        errors.append(_row_error("negative_value", f"{field} must be >= 0", field))
        return None
    if value >= MAX_PRICE:
        errors.append(_row_error("invalid_decimal", f"{field} exceeds the supported range", field))
        return None
    return format(value, "f")


# ---------------------------------------------------------------------------
# Tenant lookups (preloaded once per run)
# ---------------------------------------------------------------------------


def _load_lookups(session: Session, organization_id: str) -> dict[str, Any]:
    """Preload category paths (design example: "Apparel > Sweaters"),
    active attribute definitions per category, and units for the run."""
    category_rows = session.execute(
        text("SELECT id, parent_id, name, status FROM categories WHERE organization_id = :oid"),
        {"oid": organization_id},
    ).all()
    by_id = {str(row.id): row for row in category_rows}
    paths: dict[str, dict[str, str]] = {}
    for row in category_rows:
        segments: list[str] = []
        current = row
        # Categories are acyclic by construction; the cap bounds the walk.
        for _ in range(MAX_CATEGORY_DEPTH):
            segments.append(current.name)
            parent_key = str(current.parent_id) if current.parent_id is not None else None
            if parent_key is None or parent_key not in by_id:
                break
            current = by_id[parent_key]
        paths[" > ".join(reversed(segments))] = {"id": str(row.id), "status": row.status}
    definition_rows = session.execute(
        text(
            "SELECT category_id, key, data_type, required, options FROM attribute_definitions "
            "WHERE organization_id = :oid AND status = 'active'"
        ),
        {"oid": organization_id},
    ).all()
    definitions: dict[str, list[dict[str, Any]]] = {}
    for row in definition_rows:
        definitions.setdefault(str(row.category_id), []).append(
            {"key": row.key, "data_type": row.data_type, "required": row.required, "options": row.options}
        )
    unit_rows = session.execute(
        text("SELECT id, code FROM units_of_measure WHERE organization_id = :oid"),
        {"oid": organization_id},
    ).all()
    units_by_code = {row.code: str(row.id) for row in unit_rows}
    return {
        "categories": paths,
        "categories_by_id": {info["id"]: info["status"] for info in paths.values()},
        "definitions": definitions,
        "units_by_id": set(units_by_code.values()),
        "units": units_by_code,
    }


def _load_existing_variants(session: Session, organization_id: str, skus: list[str]) -> dict[str, dict[str, Any]]:
    """One bulk query for all file SKUs (any variant status — archived
    variants remain updatable, mirroring the catalog API)."""
    unique = sorted({sku for sku in skus if sku})
    if not unique:
        return {}
    statement = text(
        "SELECT v.sku, v.id AS variant_id, v.product_id, p.category_id, p.attributes "
        "FROM product_variants v "
        "JOIN products p ON p.id = v.product_id AND p.organization_id = v.organization_id "
        "WHERE v.organization_id = :oid AND v.sku IN :skus"
    ).bindparams(bindparam("skus", expanding=True))
    rows = session.execute(statement, {"oid": organization_id, "skus": unique}).all()
    return {
        row.sku: {
            "variant_id": str(row.variant_id),
            "product_id": str(row.product_id),
            "category_id": str(row.category_id),
            "attributes": row.attributes or {},
        }
        for row in rows
    }


# ---------------------------------------------------------------------------
# Attribute coercion and validation (mirrors catalog.service semantics)
# ---------------------------------------------------------------------------


def _coerce_attribute_value(definition: dict[str, Any], raw: str, field: str, errors: list[dict]) -> Any:
    """Coerce a CSV string cell to the definition's typed value; None on error."""
    key = definition["key"]
    data_type = definition["data_type"]
    if data_type == "text":
        return raw
    if data_type == "number":
        try:
            value = Decimal(raw)
        except InvalidOperation:
            errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be a number", field))
            return None
        if not value.is_finite():
            errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be a finite number", field))
            return None
        return int(value) if value == value.to_integral_value() else float(value)
    if data_type == "boolean":
        lowered = raw.lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
        errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be true or false", field))
        return None
    options = definition["options"] or []
    if raw not in options:
        errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be one of {options}", field))
        return None
    return raw


def _resolve_attributes(
    definitions: list[dict[str, Any]],
    raw_attributes: dict[str, str],
    base_attributes: dict[str, Any],
    errors: list[dict],
) -> dict[str, Any]:
    """Merge attr:<key> CSV cells over the base (the existing product's
    attributes on update rows, empty on creates); coerce each provided
    cell to the definition's type. Empty cells drop the key so existing
    values survive updates."""
    by_key = {definition["key"]: definition for definition in definitions}
    resolved = dict(base_attributes)
    for key, raw in raw_attributes.items():
        if raw == "":
            continue
        definition = by_key.get(key)
        if definition is None:
            errors.append(_row_error("unknown_attribute", f"unknown attribute '{key}'", f"attributes.{key}"))
            continue
        value = _coerce_attribute_value(definition, raw, f"attributes.{key}", errors)
        if value is not None:
            resolved[key] = value
    return resolved


def _check_attributes_against_definitions(
    definitions: list[dict[str, Any]], attributes: dict[str, Any], errors: list[dict]
) -> None:
    """Validate a final attributes dict against the category's current
    definitions — in-memory mirror of catalog.service._validate_attributes
    (unknown key, missing required, type/option mismatch) as row errors."""
    by_key = {definition["key"]: definition for definition in definitions}
    for definition in definitions:
        if definition["required"] and definition["key"] not in attributes:
            errors.append(
                _row_error(
                    "missing_required_attribute",
                    f"attribute '{definition['key']}' is required",
                    f"attributes.{definition['key']}",
                )
            )
    for key, value in attributes.items():
        definition = by_key.get(key)
        if definition is None:
            errors.append(_row_error("unknown_attribute", f"unknown attribute '{key}'", f"attributes.{key}"))
            continue
        field = f"attributes.{key}"
        data_type = definition["data_type"]
        if data_type == "text" and not isinstance(value, str):
            errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be text", field))
        elif data_type == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be a number", field))
        elif data_type == "boolean" and not isinstance(value, bool):
            errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be a boolean", field))
        elif data_type == "single_select":
            options = definition["options"] or []
            if not isinstance(value, str) or value not in options:
                errors.append(_row_error("invalid_attribute", f"attribute '{key}' must be one of {options}", field))


# ---------------------------------------------------------------------------
# Per-row validation (preview)
# ---------------------------------------------------------------------------


def _validate_row(
    row: dict[str, str],
    *,
    lookups: dict[str, Any],
    existing: dict[str, dict[str, Any]],
    seen_skus: set[str],
) -> tuple[dict[str, Any] | None, list[dict]]:
    """Validate one parsed row; returns (normalized_row, errors).

    Existing SKUs resolve to update rows (the category must not change);
    in-file duplicate SKUs are invalid. Empty optional cells mean
    "leave unchanged" on updates and NULL on creates.
    """
    errors: list[dict] = []
    sku = row.get("sku", "")
    name = row.get("product_name", "")
    category_path = row.get("category_path", "")
    unit_code = row.get("unit_code", "")
    barcode = row.get("barcode", "")
    description = row.get("description", "")

    if not sku:
        errors.append(_row_error("required_field_missing", "sku is required", "sku"))
    elif len(sku) > MAX_SKU_LENGTH:
        errors.append(_row_error("field_too_long", f"sku must be at most {MAX_SKU_LENGTH} characters", "sku"))
    elif sku in seen_skus:
        errors.append(_row_error("duplicate_sku_in_file", "duplicate sku within the file", "sku"))
    if not name:
        errors.append(_row_error("required_field_missing", "product_name is required", "product_name"))
    elif len(name) > MAX_NAME_LENGTH:
        errors.append(
            _row_error("field_too_long", f"product_name must be at most {MAX_NAME_LENGTH} characters", "product_name")
        )
    if not category_path:
        errors.append(_row_error("required_field_missing", "category_path is required", "category_path"))
    if not unit_code:
        errors.append(_row_error("required_field_missing", "unit_code is required", "unit_code"))
    if len(barcode) > MAX_BARCODE_LENGTH:
        errors.append(
            _row_error("field_too_long", f"barcode must be at most {MAX_BARCODE_LENGTH} characters", "barcode")
        )
    if len(description) > MAX_DESCRIPTION_LENGTH:
        errors.append(
            _row_error(
                "field_too_long", f"description must be at most {MAX_DESCRIPTION_LENGTH} characters", "description"
            )
        )
    cost_price = _parse_price(row.get("cost_price", ""), "cost_price", errors)
    sale_price = _parse_price(row.get("sale_price", ""), "sale_price", errors)

    category = lookups["categories"].get(category_path) if category_path else None
    if category_path and category is None:
        errors.append(_row_error("category_not_found", "category does not exist in this organization", "category_path"))
    unit_id = lookups["units"].get(unit_code) if unit_code else None
    if unit_code and unit_id is None:
        errors.append(_row_error("unit_not_found", "unit does not exist in this organization", "unit_code"))

    raw_attributes = {key[len(ATTR_PREFIX):]: value for key, value in row.items() if key.startswith(ATTR_PREFIX)}
    existing_info = existing.get(sku) if sku else None
    if existing_info is not None:
        action = "update"
        target_category_id = existing_info["category_id"]
        if category is not None and category["id"] != target_category_id:
            errors.append(
                _row_error(
                    "category_mismatch", "imports cannot move a product to a different category", "category_path"
                )
            )
        base_attributes = existing_info["attributes"]
    else:
        action = "create"
        if category is None:
            # Attribute validation needs the category's definitions; the
            # category error is already collected above.
            return None, errors
        if category["status"] != "active":
            errors.append(_row_error("category_archived", "category is archived", "category_path"))
        target_category_id = category["id"]
        base_attributes = {}
    definitions = lookups["definitions"].get(target_category_id, [])
    attributes = _resolve_attributes(definitions, raw_attributes, base_attributes, errors)
    _check_attributes_against_definitions(definitions, attributes, errors)

    if errors:
        return None, errors
    return {
        "action": action,
        "sku": sku,
        "product_name": name,
        "category_id": target_category_id,
        "unit_id": unit_id,
        "cost_price": cost_price,
        "sale_price": sale_price,
        "barcode": barcode or None,
        "description": description or None,
        "attributes": attributes,
        "attr_overrides": raw_attributes,
        "variant_id": existing_info["variant_id"] if existing_info else None,
        "product_id": existing_info["product_id"] if existing_info else None,
    }, []


# ---------------------------------------------------------------------------
# Job persistence helpers
# ---------------------------------------------------------------------------


def _insert_job(session: Session, organization_id: str, actor_id: str, filename: str) -> str:
    row = session.execute(
        text(
            "INSERT INTO import_jobs (organization_id, actor_id, filename) "
            "VALUES (:oid, :actor, :filename) RETURNING id"
        ),
        {"oid": organization_id, "actor": actor_id, "filename": filename},
    ).first()
    return str(row.id)


def _mark_job(session: Session, job_id: str, *, status: str, assignments: dict[str, Any] | None = None) -> None:
    """Update the job's status (+ optional columns) without committing; the
    caller decides whether the request pipeline or an explicit commit
    persists it."""
    sets = ["status = :status", "updated_at = now()"]
    params: dict[str, Any] = {"status": status, "id": job_id}
    for field, value in (assignments or {}).items():
        if field in _JSONB_FIELDS:
            sets.append(f"{field} = CAST(:{field} AS jsonb)")
            params[field] = json.dumps(value)
        else:
            sets.append(f"{field} = :{field}")
            params[field] = value
    session.execute(text(f"UPDATE import_jobs SET {', '.join(sets)} WHERE id = :id"), params)


def _reject_job(session: Session, job_id: str, *, total_rows: int = 0) -> None:
    """Persist a rejected job, then let the caller raise the 4xx.

    Deliberate commit-before-raise: the request pipeline rolls back on the
    exception that follows, so the rejected job must be committed here to
    remain queryable (lifecycle §2.1.3.4: validating → rejected).
    """
    _mark_job(session, job_id, status="rejected", assignments={"total_rows": total_rows})
    session.commit()


def _load_job(session: Session, organization_id: str, job_id: str, *, detail: bool) -> Any:
    fields = JOB_DETAIL_FIELDS if detail else JOB_SUMMARY_FIELDS
    row = session.execute(
        text(f"SELECT {fields} FROM import_jobs WHERE organization_id = :oid AND id = :jid"),
        {"oid": organization_id, "jid": job_id},
    ).first()
    if row is None:
        raise NotFoundError("import job not found", code="import_not_found")
    return row


def _job_view(row: Any, *, detail: bool) -> dict:
    view = {
        "id": row.id,
        "filename": row.filename,
        "status": row.status,
        "total_rows": row.total_rows,
        "counts": row.counts or {},
        "actor_id": row.actor_id,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "committed_at": row.committed_at,
    }
    if detail:
        view["validation_results"] = row.validation_results or []
    return view


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def preview_import(session: Session, ctx: TenantContext, *, filename: str, content: bytes) -> dict:
    """Validate the uploaded CSV fully; persist only the job + row results."""
    settings = get_settings()
    oid = str(ctx.organization_id)
    job_id = _insert_job(session, oid, str(ctx.user.id), filename)

    if not filename.lower().endswith(".csv"):
        _reject_job(session, job_id)
        raise ValidationError(
            "only CSV files are accepted",
            code="unsupported_file_type",
            details=[{"field": "file", "message": "filename must end with .csv"}],
        )
    if len(content) > settings.max_import_bytes:
        _reject_job(session, job_id)
        raise PayloadTooLargeError(
            f"file exceeds the {settings.max_import_bytes} byte "
            f"({settings.max_import_bytes // (1024 * 1024)} MB) import limit",
            code="file_too_large",
            details=[{"field": "file", "message": f"maximum {settings.max_import_bytes} bytes"}],
        )
    if _looks_executable(content):
        _reject_job(session, job_id)
        raise ValidationError(
            "executable or binary files are not accepted",
            code="unsupported_file_type",
            details=[{"field": "file", "message": "upload must be a plain CSV file"}],
        )
    try:
        rows = _decode_and_parse(content)
    except ValidationError:
        _reject_job(session, job_id)
        raise
    if len(rows) > settings.max_import_rows:
        _reject_job(session, job_id, total_rows=len(rows))
        raise ValidationError(
            f"file exceeds the {settings.max_import_rows} row import limit",
            code="file_too_large",
            details=[{"field": "file", "message": f"maximum {settings.max_import_rows} rows"}],
        )

    lookups = _load_lookups(session, oid)
    existing = _load_existing_variants(session, oid, [row.get("sku", "") for _, row in rows])
    results: list[dict] = []
    valid_rows: list[dict] = []
    seen_skus: set[str] = set()
    for row_number, row in rows:
        resolved, errors = _validate_row(row, lookups=lookups, existing=existing, seen_skus=seen_skus)
        if row.get("sku"):
            seen_skus.add(row["sku"])
        if errors:
            results.append({"row_number": row_number, "status": "invalid", "action": None, "errors": errors})
        else:
            results.append({"row_number": row_number, "status": "valid", "action": resolved["action"], "errors": []})
            valid_rows.append({"row_number": row_number, **resolved})
    counts = {"valid": len(valid_rows), "invalid": len(rows) - len(valid_rows)}
    # Preview persists ONLY the job + row results — never catalog rows (§2.2.2.10).
    _mark_job(
        session,
        job_id,
        status="validated",
        assignments={
            "total_rows": len(rows),
            "counts": counts,
            "validation_results": results,
            "rows_data": valid_rows,
        },
    )
    return {"job_id": job_id, "filename": filename, "total_rows": len(rows), "rows": results, "counts": counts}


# ---------------------------------------------------------------------------
# Commit
# ---------------------------------------------------------------------------


def _revalidate_stored_row(
    stored: dict[str, Any],
    *,
    lookups: dict[str, Any],
    existing: dict[str, dict[str, Any]],
    seen_skus: set[str],
) -> list[dict]:
    """Commit-time re-validation of a stored preview-valid row with fresh
    lookups. Empty result = apply as previewed; otherwise the row is
    counted failed (D3 — a stale row is never silently applied)."""
    errors: list[dict] = []
    sku = stored["sku"]
    if sku in seen_skus:
        errors.append(_row_error("duplicate_sku_in_file", "duplicate sku within the file", "sku"))
    existing_info = existing.get(sku)
    if existing_info is not None:
        if stored["action"] != "update":
            # The SKU was created after preview — never silently convert
            # the planned create into an update (D3).
            errors.append(_row_error("sku_already_exists", "sku was created after the preview", "sku"))
        elif existing_info["category_id"] != stored["category_id"]:
            errors.append(
                _row_error("category_mismatch", "the product's category changed after the preview", "category_path")
            )
    elif stored["action"] != "create":
        errors.append(_row_error("sku_not_found", "the sku no longer exists in the catalog", "sku"))
    category_status = lookups["categories_by_id"].get(stored["category_id"])
    if category_status is None:
        errors.append(_row_error("category_not_found", "category no longer exists", "category_path"))
    elif stored["action"] == "create" and category_status != "active":
        errors.append(_row_error("category_archived", "category was archived after the preview", "category_path"))
    if stored["unit_id"] not in lookups["units_by_id"]:
        errors.append(_row_error("unit_not_found", "unit no longer exists", "unit_code"))
    if stored["action"] == "update" and existing_info is not None:
        # Re-merge the CSV attr cells over the product's CURRENT attributes
        # so post-preview attribute changes survive unless overridden.
        definitions = lookups["definitions"].get(existing_info["category_id"], [])
        merged = _resolve_attributes(definitions, stored["attr_overrides"], existing_info["attributes"], errors)
        _check_attributes_against_definitions(definitions, merged, errors)
        stored["attributes"] = merged
        stored["variant_id"] = existing_info["variant_id"]
        stored["product_id"] = existing_info["product_id"]
    else:
        definitions = lookups["definitions"].get(stored["category_id"], [])
        _check_attributes_against_definitions(definitions, stored["attributes"], errors)
    return errors


def _apply_create(session: Session, organization_id: str, row: dict[str, Any]) -> None:
    """INSERT the product + its single import variant (mirrors the catalog
    create_product statements; conflicts are contained by the per-row
    SAVEPOINT in commit_import)."""
    product = session.execute(
        text(
            "INSERT INTO products (organization_id, category_id, name, description, attributes) "
            "VALUES (:oid, :cid, :name, :description, CAST(:attributes AS jsonb)) RETURNING id"
        ),
        {
            "oid": organization_id,
            "cid": row["category_id"],
            "name": row["product_name"],
            "description": row["description"],
            "attributes": json.dumps(row["attributes"]),
        },
    ).first()
    session.execute(
        text(
            "INSERT INTO product_variants (organization_id, product_id, unit_id, sku, barcode, cost_price, sale_price) "
            "VALUES (:oid, :pid, :uid, :sku, :barcode, :cost, :sale)"
        ),
        {
            "oid": organization_id,
            "pid": str(product.id),
            "uid": row["unit_id"],
            "sku": row["sku"],
            "barcode": row["barcode"],
            "cost": row["cost_price"],
            "sale": row["sale_price"],
        },
    )


def _apply_update(session: Session, organization_id: str, row: dict[str, Any]) -> None:
    """UPDATE the product + variant (mirrors the catalog update_product /
    update_variant statements). Empty optional cells keep current values."""
    session.execute(
        text(
            "UPDATE products SET name = :name, "
            "description = COALESCE(:description, description), "
            "attributes = CAST(:attributes AS jsonb), updated_at = now() "
            "WHERE organization_id = :oid AND id = :pid"
        ),
        {
            "name": row["product_name"],
            "description": row["description"],
            "attributes": json.dumps(row["attributes"]),
            "oid": organization_id,
            "pid": row["product_id"],
        },
    )
    session.execute(
        text(
            "UPDATE product_variants SET unit_id = :uid, cost_price = :cost, sale_price = :sale, "
            "barcode = COALESCE(:barcode, barcode), updated_at = now() "
            "WHERE organization_id = :oid AND id = :vid"
        ),
        {
            "uid": row["unit_id"],
            "cost": row["cost_price"],
            "sale": row["sale_price"],
            "barcode": row["barcode"],
            "oid": organization_id,
            "vid": row["variant_id"],
        },
    )


def commit_import(session: Session, ctx: TenantContext, *, job_id: str) -> dict:
    """Apply all preview-valid rows in ONE transaction (D3).

    Commit-time re-validation catches rows invalidated since preview (e.g.
    a SKU created after preview: the preview action no longer matches and
    the row is counted failed, never silently applied). Per-row failures
    roll back only that row's SAVEPOINT; an unexpected error rolls back
    the entire commit and marks the job failed (§2.1.3.4).
    """
    oid = str(ctx.organization_id)
    job = session.execute(
        text(f"SELECT {JOB_COMMIT_FIELDS} FROM import_jobs WHERE organization_id = :oid AND id = :jid"),
        {"oid": oid, "jid": job_id},
    ).first()
    if job is None:
        raise NotFoundError("import job not found", code="import_not_found")
    if job.status != "validated":
        raise ConflictError("import job is not awaiting commit", code="import_stale")
    rows: list[dict[str, Any]] = job.rows_data or []
    counts = {
        "created": 0,
        "updated": 0,
        "skipped": max((job.total_rows or 0) - len(rows), 0),
        "failed": 0,
    }
    lookups = _load_lookups(session, oid)
    existing = _load_existing_variants(session, oid, [row.get("sku", "") for row in rows])
    seen_skus: set[str] = set()
    try:
        for stored in rows:
            nested = session.begin_nested()
            try:
                errors = _revalidate_stored_row(stored, lookups=lookups, existing=existing, seen_skus=seen_skus)
                if errors:
                    nested.rollback()
                    counts["failed"] += 1
                    continue
                if stored["action"] == "create":
                    _apply_create(session, oid, stored)
                    counts["created"] += 1
                else:
                    _apply_update(session, oid, stored)
                    counts["updated"] += 1
                seen_skus.add(stored["sku"])
                nested.commit()  # release the SAVEPOINT — work stays in the outer transaction
            except (IntegrityError, DataError):
                nested.rollback()
                counts["failed"] += 1
        session.execute(
            text(
                "UPDATE import_jobs SET status = 'committed', counts = CAST(:counts AS jsonb), "
                "committed_at = now(), updated_at = now() WHERE id = :id"
            ),
            {"counts": json.dumps(counts), "id": job_id},
        )
        write_audit(
            session,
            organization_id=oid,
            actor_id=str(ctx.user.id),
            action="import.committed",
            entity_type="import_job",
            entity_id=job_id,
            metadata={"filename": job.filename, "counts": counts},
        )
        detail = _load_job(session, oid, job_id, detail=True)
        return {"counts": counts, "job": _job_view(detail, detail=True)}
    except Exception:
        # Unexpected error: roll back the entire commit (D3) and mark the
        # job failed (§2.1.3.4). The job row itself was persisted by the
        # preview request, so it survives this rollback.
        session.rollback()
        # set_config(..., true) is transaction-local: re-establish the
        # tenant context the rollback just destroyed before writing the
        # failed status, then commit it explicitly (the re-raised exception
        # below would otherwise roll the request transaction back again).
        set_tenant_context(session, oid)
        set_user_context(session, str(ctx.user.id))
        session.execute(
            text("UPDATE import_jobs SET status = 'failed', updated_at = now() WHERE id = :id"),
            {"id": job_id},
        )
        session.commit()
        raise


# ---------------------------------------------------------------------------
# Job queries
# ---------------------------------------------------------------------------


def list_jobs(session: Session, ctx: TenantContext, *, limit: int, offset: int) -> dict:
    oid = str(ctx.organization_id)
    base_sql = f"SELECT {JOB_SUMMARY_FIELDS} FROM import_jobs WHERE organization_id = :oid"
    total = session.execute(text(f"SELECT count(*) FROM ({base_sql}) c"), {"oid": oid}).scalar_one()
    rows = session.execute(
        text(f"{base_sql} ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset"),
        {"oid": oid, "limit": limit, "offset": offset},
    ).all()
    return paginate([_job_view(row, detail=False) for row in rows], total, limit, offset)


def get_job(session: Session, ctx: TenantContext, job_id: str) -> dict:
    row = _load_job(session, str(ctx.organization_id), job_id, detail=True)
    return _job_view(row, detail=True)
