"""Dev-only seed command (task 3.6) — EXPLICIT, never automatic, never in production.

Creates two fictional organizations with different category/attribute structures
and deliberately overlapping SKUs and warehouse codes, proving tenant-scoped
uniqueness: both organizations coexist with identical SKU strings.

Run manually via the tools container:
    docker compose run --rm -T backend python scripts/seed_dev.py

Seeded owner accounts (dev database only, password: SeedPass1234):
    owner@northwind-dev.test  (Northwind Traders)
    owner@contoso-dev.test    (Contoso Goods)

Idempotent: every entity is checked for existence before insert, so re-running
is safe and reports what already existed. Aborts unless ENV=development.
"""
import json
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from inventory_os.core.security import hash_password

DEV_PASSWORD = "SeedPass1234"

# Both organizations deliberately share SKU "SKU-001" and warehouse code "MAIN".
ORGS = [
    {
        "slug": "northwind-dev",
        "name": "Northwind Traders",
        "owner_email": "owner@northwind-dev.test",
        "industry": "retail",
        # Structure A: Electronics > Laptops with typed attributes.
        "categories": [("Electronics", None), ("Laptops", "Electronics")],
        "attributes": [
            ("Laptops", "brand", "Brand", "text", True, None),
            ("Laptops", "ram_gb", "RAM (GB)", "number", False, None),
            ("Laptops", "gaming", "Gaming", "boolean", False, None),
        ],
        "products": [
            ("Laptops", "Thinkpad X1", {"brand": "Lenovo", "ram_gb": 16, "gaming": False},
             "SKU-001", "950.0000", "1499.0000"),
            ("Laptops", "Legion Pro", {"brand": "Lenovo", "ram_gb": 32, "gaming": True},
             "SKU-002", "1200.0000", "2199.0000"),
        ],
    },
    {
        "slug": "contoso-dev",
        "name": "Contoso Goods",
        "owner_email": "owner@contoso-dev.test",
        "industry": "wholesale",
        # Structure B: Apparel > Sweaters with a different attribute shape.
        "categories": [("Apparel", None), ("Sweaters", "Apparel")],
        "attributes": [
            ("Sweaters", "material", "Material", "single_select", True, ["wool", "cotton", "cashmere"]),
            ("Sweaters", "organic", "Organic", "boolean", False, None),
        ],
        "products": [
            ("Sweaters", "Merino Crew", {"material": "wool", "organic": True},
             "SKU-001", "18.0000", "49.0000"),
            ("Sweaters", "Cotton V-Neck", {"material": "cotton", "organic": False},
             "SKU-003", "9.5000", "25.0000"),
        ],
    },
]


def _existing(session: Session, sql: str, params: dict[str, Any]) -> Any:
    return session.execute(text(sql), params).scalar()


def _seed_organization(session: Session, spec: dict, counters: dict) -> str:
    # Owner user. RLS hides the users table from the app role unless
    # id = current_app_user(), so the existence check goes through the
    # SECURITY DEFINER auth lookup instead of a raw SELECT.
    user_id = _existing(
        session, "SELECT id FROM app_auth_lookup_user(:email)", {"email": spec["owner_email"]}
    )
    if user_id is None:
        user_id = session.execute(
            text("SELECT app_register_user(:email, :hash)"),
            {"email": spec["owner_email"], "hash": hash_password(DEV_PASSWORD)},
        ).scalar_one()
        counters["users"] += 1

    # Act as this user so the organizations_select membership policy applies
    # to the slug lookup below.
    session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})

    # Organization + settings + owner membership (atomic SECURITY DEFINER).
    org_id = _existing(session, "SELECT id FROM organizations WHERE slug = :slug", {"slug": spec["slug"]})
    if org_id is None:
        org_id = session.execute(
            text("SELECT app_create_organization(:name, :slug, :industry, 'USD', 'UTC', :owner)"),
            {"name": spec["name"], "slug": spec["slug"], "industry": spec["industry"], "owner": str(user_id)},
        ).scalar_one()
        counters["organizations"] += 1

    # Tenant context for the RLS-scoped catalog inserts below.
    session.execute(text("SELECT set_config('app.organization_id', :oid, true)"), {"oid": str(org_id)})

    # Unit of measure (shared code "pcs" in both organizations).
    unit_id = _existing(
        session, "SELECT id FROM units_of_measure WHERE organization_id = :oid AND code = 'pcs'", {"oid": str(org_id)}
    )
    if unit_id is None:
        unit_id = session.execute(
            text(
                "INSERT INTO units_of_measure (organization_id, code, name, precision) "
                "VALUES (:oid, 'pcs', 'Pieces', 0) RETURNING id"
            ),
            {"oid": str(org_id)},
        ).scalar_one()
        counters["units"] += 1

    # Warehouse (shared code "MAIN" in both organizations).
    warehouse_id = _existing(
        session, "SELECT id FROM warehouses WHERE organization_id = :oid AND code = 'MAIN'", {"oid": str(org_id)}
    )
    if warehouse_id is None:
        session.execute(
            text("INSERT INTO warehouses (organization_id, code, name) VALUES (:oid, 'MAIN', 'Main Warehouse')"),
            {"oid": str(org_id)},
        )
        counters["warehouses"] += 1

    # Categories (root first, then children).
    category_ids: dict[str, str] = {}
    for name, parent_name in spec["categories"]:
        parent_id = category_ids[parent_name] if parent_name else None
        existing_id = _existing(
            session,
            "SELECT id FROM categories WHERE organization_id = :oid AND name = :name "
            "AND parent_id IS NOT DISTINCT FROM :parent",
            {"oid": str(org_id), "name": name, "parent": parent_id},
        )
        if existing_id is None:
            existing_id = session.execute(
                text(
                    "INSERT INTO categories (organization_id, parent_id, name) "
                    "VALUES (:oid, :parent, :name) RETURNING id"
                ),
                {"oid": str(org_id), "parent": parent_id, "name": name},
            ).scalar_one()
            counters["categories"] += 1
        category_ids[name] = str(existing_id)

    # Attribute definitions.
    for category_name, key, label, data_type, required, options in spec["attributes"]:
        existing_id = _existing(
            session,
            "SELECT id FROM attribute_definitions WHERE organization_id = :oid AND category_id = :cid AND key = :key",
            {"oid": str(org_id), "cid": category_ids[category_name], "key": key},
        )
        if existing_id is None:

            session.execute(
                text(
                    "INSERT INTO attribute_definitions "
                    "(organization_id, category_id, key, label, data_type, required, options) "
                    "VALUES (:oid, :cid, :key, :label, :data_type, :required, CAST(:options AS jsonb))"
                ),
                {
                    "oid": str(org_id),
                    "cid": category_ids[category_name],
                    "key": key,
                    "label": label,
                    "data_type": data_type,
                    "required": required,
                    "options": json.dumps(options) if options is not None else None,
                },
            )
            counters["attribute_definitions"] += 1

    # Products with one variant each (SKU "SKU-001" overlaps across organizations).
    for category_name, name, attributes, sku, cost, sale in spec["products"]:
        product_id = _existing(
            session, "SELECT id FROM products WHERE organization_id = :oid AND name = :name",
            {"oid": str(org_id), "name": name},
        )
        if product_id is None:

            product_id = session.execute(
                text(
                    "INSERT INTO products (organization_id, category_id, name, attributes) "
                    "VALUES (:oid, :cid, :name, CAST(:attributes AS jsonb)) RETURNING id"
                ),
                {"oid": str(org_id), "cid": category_ids[category_name], "name": name,
                 "attributes": json.dumps(attributes)},
            ).scalar_one()
            session.execute(
                text(
                    "INSERT INTO product_variants "
                    "(organization_id, product_id, unit_id, sku, cost_price, sale_price) "
                    "VALUES (:oid, :pid, :uid, :sku, :cost, :sale)"
                ),
                {"oid": str(org_id), "pid": str(product_id), "uid": str(unit_id),
                 "sku": sku, "cost": cost, "sale": sale},
            )
            counters["products"] += 1
            counters["variants"] += 1

    return str(org_id)


def seed(session: Session) -> dict:
    """Idempotently seed the two dev organizations; returns per-entity created counts."""
    counters = {
        "users": 0, "organizations": 0, "units": 0, "warehouses": 0,
        "categories": 0, "attribute_definitions": 0, "products": 0, "variants": 0,
    }
    org_ids = []
    for spec in ORGS:
        org_ids.append(_seed_organization(session, spec, counters))
    session.commit()
    return {"created": counters, "organization_ids": org_ids}


def main() -> None:
    from inventory_os.config import get_settings
    from inventory_os.database import get_engine

    settings = get_settings()
    if settings.env != "development":
        raise SystemExit("seed_dev refuses to run outside ENV=development")

    engine = get_engine(settings)
    with Session(engine) as session:
        result = seed(session)
    print("SEED-OK", result["created"])
    print("organization_ids", result["organization_ids"])


if __name__ == "__main__":
    main()