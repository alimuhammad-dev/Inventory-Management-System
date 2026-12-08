"""Registers all module routers under the /api/v1 prefix."""

from fastapi import APIRouter

MODULE_ROUTERS = [
    ("auth", "inventory_os.modules.auth.router.router"),
    ("organizations", "inventory_os.modules.organizations.router.router"),
    ("inventory", "inventory_os.modules.inventory.router.router"),
    ("analytics", "inventory_os.modules.analytics.router.router"),
    ("imports", "inventory_os.modules.imports.router.router"),
    ("admin", "inventory_os.modules.admin.router.router"),
]

# Routers mounted directly under /api/v1 (no module prefix), e.g. POST /invitations/accept.
# Catalog + order routes are top-level by design: /categories, /products, /suppliers,
# /purchase-orders, /sales-orders (§2.2.2 route table).
TOP_LEVEL_ROUTERS = [
    "inventory_os.modules.organizations.router.accept_router",
    "inventory_os.modules.organizations.router.audit_router",
    "inventory_os.modules.catalog.router.router",
    "inventory_os.modules.inventory.router.reorder_router",
    "inventory_os.modules.purchasing.router.router",
    "inventory_os.modules.sales.router.router",
    "inventory_os.modules.analytics.router.dashboard_router",
]


def register_modules(api_router: APIRouter) -> None:
    from importlib import import_module

    for _name, _path in MODULE_ROUTERS:
        module = import_module(_path.rsplit('.', 1)[0])
        api_router.include_router(module.router, prefix=f'/{_name}')

    for _path in TOP_LEVEL_ROUTERS:
        _module_path, _, _attr = _path.rpartition('.')
        module = import_module(_module_path)
        api_router.include_router(getattr(module, _attr))
