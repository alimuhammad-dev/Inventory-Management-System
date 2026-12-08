"""Server-side permission matrix for the six fixed roles (design §2.1.2).

Roles are never taken from the client; they are resolved from the verified
active membership on every request.
"""

ROLE_OWNER = "owner"
ROLE_INVENTORY_MANAGER = "inventory_manager"
ROLE_WAREHOUSE_STAFF = "warehouse_staff"
ROLE_PURCHASING_STAFF = "purchasing_staff"
ROLE_SALES_STAFF = "sales_staff"
ROLE_VIEWER = "viewer"

ALL_ROLES = [
    ROLE_OWNER,
    ROLE_INVENTORY_MANAGER,
    ROLE_WAREHOUSE_STAFF,
    ROLE_PURCHASING_STAFF,
    ROLE_SALES_STAFF,
    ROLE_VIEWER,
]

READ_PERMISSIONS = [
    "catalog.read",
    "parties.read",
    "warehouses.read",
    "stock.read",
    "orders.read",
    "members.read",
    "analytics.view",
]

FULL_PERMISSIONS = [*READ_PERMISSIONS,
    "org.profile.write",
    "team.write",
    "catalog.write",
    "suppliers.write",
    "customers.write",
    "warehouses.write",
    "stock.adjust",
    "stock.transfer",
    "po.write",
    "receive.post",
    "so.write",
    "fulfill.post",
    "imports.run",
    "audit.read",
]

ROLE_PERMISSIONS: dict[str, set[str]] = {
    ROLE_OWNER: set(FULL_PERMISSIONS),
    ROLE_INVENTORY_MANAGER: set(FULL_PERMISSIONS) - {"org.profile.write", "team.write"},
    ROLE_WAREHOUSE_STAFF: set(READ_PERMISSIONS) | {"stock.adjust", "stock.transfer", "receive.post", "fulfill.post"},
    ROLE_PURCHASING_STAFF: set(READ_PERMISSIONS) | {"suppliers.write", "po.write", "receive.post"},
    ROLE_SALES_STAFF: set(READ_PERMISSIONS) | {"customers.write", "so.write", "fulfill.post"},
    ROLE_VIEWER: set(READ_PERMISSIONS),
}


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())