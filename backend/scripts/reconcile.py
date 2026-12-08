"""Reconciliation command (tasks 4.5, spec §4.2(4)).

Compares SUM(quantity) per (variant, warehouse) against on_hand and reports
every divergence; also verifies the runtime role holds no UPDATE/DELETE
privilege on stock_movements (append-only enforced by privileges). Non-zero
exit on any divergence or privilege violation; runnable in CI.

Connects with migration credentials: the RLS policies explicitly admit
inventoryos_migrate, so reconciliation sees every tenant (the runtime role
without a tenant context would see nothing by design).
"""
import sys

from sqlalchemy import create_engine, text

from inventory_os.config import get_settings

DIVERGED_BALANCES = """
SELECT l.organization_id, l.variant_id, l.warehouse_id, l.on_hand,
       COALESCE(m.total, 0) AS movement_sum
FROM inventory_levels l
LEFT JOIN (
    SELECT organization_id, variant_id, warehouse_id, SUM(quantity) AS total
    FROM stock_movements GROUP BY organization_id, variant_id, warehouse_id
) m ON m.organization_id = l.organization_id
   AND m.variant_id = l.variant_id AND m.warehouse_id = l.warehouse_id
WHERE l.on_hand <> COALESCE(m.total, 0)
"""

ORPHAN_MOVEMENTS = """
SELECT m.organization_id, m.variant_id, m.warehouse_id, m.total AS movement_sum
FROM (
    SELECT organization_id, variant_id, warehouse_id, SUM(quantity) AS total
    FROM stock_movements GROUP BY organization_id, variant_id, warehouse_id
) m
LEFT JOIN inventory_levels l ON l.organization_id = m.organization_id
   AND l.variant_id = m.variant_id AND l.warehouse_id = l.warehouse_id
WHERE l.id IS NULL AND m.total <> 0
"""


def main() -> int:
    settings = get_settings()
    engine = create_engine(settings.migration_database_url)
    failures = 0
    with engine.connect() as conn:
        for privilege in ("UPDATE", "DELETE"):
            allowed = conn.execute(
                text("SELECT has_table_privilege('inventoryos_app', 'stock_movements', :p)"),
                {"p": privilege},
            ).scalar_one()
            status = "ALLOWED (FAIL)" if allowed else "denied -> OK"
            print(f"privilege: inventoryos_app {privilege} on stock_movements: {status}")
            failures += int(allowed)

        levels = conn.execute(text("SELECT count(*) FROM inventory_levels")).scalar_one()
        print(f"levels checked: {levels}")

        for row in conn.execute(text(DIVERGED_BALANCES)).all():
            print(
                f"divergence: org={row.organization_id} variant={row.variant_id} "
                f"warehouse={row.warehouse_id} on_hand={row.on_hand} movement_sum={row.movement_sum}"
            )
            failures += 1
        for row in conn.execute(text(ORPHAN_MOVEMENTS)).all():
            print(
                f"divergence (no balance row): org={row.organization_id} variant={row.variant_id} "
                f"warehouse={row.warehouse_id} movement_sum={row.movement_sum}"
            )
            failures += 1

    if failures:
        print(f"reconciliation FAILED ({failures} problem(s))")
        return 1
    print("reconciliation OK: movement sums equal balances; stock_movements append-only")
    return 0


if __name__ == "__main__":
    sys.exit(main())