/**
 * Client-side mirror of the server permission matrix (design §2.1.2).
 * UX-level gating ONLY — the server remains the single enforcer; every
 * mutation still goes through the backend permission dependency.
 */

const CATALOG_WRITERS = new Set(['owner', 'inventory_manager'])
const SUPPLIER_WRITERS = new Set(['owner', 'inventory_manager', 'purchasing_staff'])
const CUSTOMER_WRITERS = new Set(['owner', 'inventory_manager', 'sales_staff'])
const WAREHOUSE_WRITERS = new Set(['owner', 'inventory_manager'])
const STOCK_WRITERS = new Set(['owner', 'inventory_manager', 'warehouse_staff'])

export function canWriteCatalog(role: string): boolean {
  return CATALOG_WRITERS.has(role)
}

export function canWriteSuppliers(role: string): boolean {
  return SUPPLIER_WRITERS.has(role)
}

export function canWriteCustomers(role: string): boolean {
  return CUSTOMER_WRITERS.has(role)
}

export function canWriteWarehouses(role: string): boolean {
  return WAREHOUSE_WRITERS.has(role)
}

export function canWriteStock(role: string): boolean {
  return STOCK_WRITERS.has(role)
}
const PURCHASE_ORDER_WRITERS = new Set(['owner', 'inventory_manager', 'purchasing_staff'])
const GOODS_RECEIVERS = new Set(['owner', 'inventory_manager', 'warehouse_staff', 'purchasing_staff'])
const SALES_ORDER_WRITERS = new Set(['owner', 'inventory_manager', 'sales_staff'])
const ORDER_FULFILLERS = new Set(['owner', 'inventory_manager', 'warehouse_staff', 'sales_staff'])

export function canWritePurchaseOrders(role: string): boolean {
  return PURCHASE_ORDER_WRITERS.has(role)
}

export function canReceiveGoods(role: string): boolean {
  return GOODS_RECEIVERS.has(role)
}

export function canWriteSalesOrders(role: string): boolean {
  return SALES_ORDER_WRITERS.has(role)
}

export function canFulfillOrders(role: string): boolean {
  return ORDER_FULFILLERS.has(role)
}
const IMPORT_RUNNERS = new Set(['owner', 'inventory_manager'])

export function canRunImports(role: string): boolean {
  return IMPORT_RUNNERS.has(role)
}
const TEAM_MANAGERS = new Set(['owner'])
const ORG_PROFILE_WRITERS = new Set(['owner'])
const AUDIT_READERS = new Set(['owner', 'inventory_manager'])

export function canManageTeam(role: string): boolean {
  return TEAM_MANAGERS.has(role)
}

export function canWriteOrgProfile(role: string): boolean {
  return ORG_PROFILE_WRITERS.has(role)
}

export function canReadAudit(role: string): boolean {
  return AUDIT_READERS.has(role)
}