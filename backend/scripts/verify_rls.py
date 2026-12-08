from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from inventory_os.config import get_settings
from inventory_os.database import get_engine

engine = get_engine(get_settings())
tables = [
    "users",
    "refresh_sessions",
    "organizations",
    "organization_members",
    "organization_settings",
    "invitations",
    "audit_logs",
    "categories",
    "attribute_definitions",
    "units_of_measure",
    "products",
    "product_variants",
    "suppliers",
    "customers",
    "product_suppliers",
    "warehouses",
    "idempotency_keys",
    "inventory_levels",
    "stock_movements",
    "stock_adjustments",
    "stock_adjustment_items",
    "stock_transfers",
    "stock_transfer_items",
    "reorder_rules",
    "purchase_orders",
    "purchase_order_items",
    "goods_receipts",
    "goods_receipt_items",
    "sales_orders",
    "sales_order_items",
    "fulfillments",
    "fulfillment_items",
]

failures = []
with engine.connect() as conn:
    for table in tables:
        count = conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        status = "OK" if count == 0 else "LEAK"
        print(f"{table}: {count} rows visible without context -> {status}")
        if count != 0:
            failures.append(table)

    # audit_logs must be append-only for the runtime role
    for statement in (
        "UPDATE audit_logs SET action = 'x'",
        "DELETE FROM audit_logs",
    ):
        try:
            conn.execute(text(statement))
            print(f"{statement}: ALLOWED (FAIL)")
            failures.append(statement)
        except ProgrammingError:
            print(f"{statement}: denied -> OK")
            conn.rollback()

    # RLS must be enabled AND forced on every table
    rows = conn.execute(
        text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relname = ANY(:tabs)"
        ),
        {"tabs": tables},
    ).all()
    for name, rls, forced in rows:
        ok = rls and forced
        print(f"{name}: rls={rls} forced={forced} -> {'OK' if ok else 'FAIL'}")
        if not ok:
            failures.append(name)

if failures:
    raise SystemExit(f"FAILURES: {failures}")
print("RLS-FAIL-CLOSED-OK")