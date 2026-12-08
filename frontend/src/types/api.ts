/**
 * Shared API types.
 *
 * Money and quantities travel as JSON strings (design D8): `DecimalString`
 * values must never be coerced with Number()/parseFloat — use a dedicated
 * decimal library when arithmetic is needed.
 */
export type DecimalString = string

export interface ApiErrorDetail {
  field?: string
  message: string
  /** Present on insufficient_stock errors (design D12). */
  available?: string
  requested?: string
  /** Present on over_receipt/over_ship errors (tasks.md §5.5). */
  outstanding?: string
}

export interface User {
  id: string
  email: string
}

export interface Membership {
  organization_id: string
  organization_name: string
  slug: string
  role: string
}

export interface MeResponse {
  user: User
  memberships: Membership[]
  is_platform_admin: boolean
}

export interface AuthResponse {
  access_token: string
  token_type: string
  expires_in: number
  user: User
}

export interface Organization {
  id: string
  name: string
  slug: string
  industry: string | null
  status: string
  currency: string
  timezone: string
  created_at: string
  updated_at: string
  /** Present on membership-scoped responses (create/list/get). */
  role?: string
}

export type Role =
  | 'owner'
  | 'inventory_manager'
  | 'warehouse_staff'
  | 'purchasing_staff'
  | 'sales_staff'
  | 'viewer'
// --- Catalog (Phase 3) ---

export interface Page<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface Category {
  id: string
  name: string
  parent_id: string | null
  status: string
  created_at: string
  updated_at: string
}

export interface CategoryTreeNode extends Category {
  children: CategoryTreeNode[]
}

export type AttributeDataType = 'text' | 'number' | 'boolean' | 'single_select'

export interface AttributeDefinition {
  id: string
  category_id: string
  key: string
  label: string
  data_type: AttributeDataType
  required: boolean
  options: string[] | null
  status: string
  created_at: string
  updated_at: string
}

export interface Unit {
  id: string
  code: string
  name: string
  precision: number
  created_at: string
  updated_at: string
}

export interface Variant {
  id: string
  product_id: string
  unit_id: string
  sku: string
  barcode: string | null
  cost_price: DecimalString
  sale_price: DecimalString
  option_values: Record<string, unknown> | null
  status: string
  created_at: string
  updated_at: string
}

export interface Product {
  id: string
  category_id: string
  name: string
  description: string | null
  status: string
  attributes: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface ProductDetail extends Product {
  variants: Variant[]
}

export interface Party {
  id: string
  name: string
  email: string | null
  phone: string | null
  address: string | null
  status: string
  created_at: string
  updated_at: string
}

export interface Warehouse {
  id: string
  code: string
  name: string
  address: string | null
  status: string
  created_at: string
  updated_at: string
}
// --- Inventory (Phase 4) ---

export interface ReorderRule {
  id: string
  variant_id: string
  warehouse_id: string
  threshold: DecimalString
  reorder_quantity: DecimalString
  created_at: string
  updated_at: string
}

export interface InventoryLevel {
  id: string
  variant_id: string
  sku: string
  product_id: string
  product_name: string
  warehouse_id: string
  warehouse_code: string
  warehouse_name: string
  on_hand: DecimalString
  unit_code: string
  reorder_rule: ReorderRule | null
}

export type MovementType = 'receipt' | 'fulfillment' | 'transfer_out' | 'transfer_in' | 'adjustment'

export interface StockMovement {
  id: string
  variant_id: string
  sku: string
  warehouse_id: string
  warehouse_code: string
  quantity: DecimalString
  type: MovementType
  reference_type: string
  reference_id: string | null
  actor_id: string
  occurred_at: string
}

export interface AdjustmentLineResult {
  variant_id: string
  warehouse_id: string
  quantity: DecimalString
  movement_id: string
  on_hand: DecimalString
}

export interface AdjustmentResult {
  id: string
  reason: string
  reference: string | null
  status: string
  lines: AdjustmentLineResult[]
  created_at: string
}

export interface TransferLineResult {
  variant_id: string
  quantity: DecimalString
  out_movement_id: string
  in_movement_id: string
  source_on_hand: DecimalString
  destination_on_hand: DecimalString
}

export interface TransferResult {
  id: string
  source_warehouse_id: string
  destination_warehouse_id: string
  status: string
  lines: TransferLineResult[]
  created_at: string
}// --- Orders (Phase 5) ---

export type PurchaseOrderStatus =
  | 'draft'
  | 'submitted'
  | 'partially_received'
  | 'received'
  | 'cancelled'

export interface PurchaseOrderLine {
  id: string
  variant_id: string
  sku: string
  ordered_quantity: DecimalString
  unit_cost: DecimalString
  received_quantity: DecimalString
  outstanding_quantity: DecimalString
}

export interface PurchaseOrder {
  id: string
  supplier_id: string
  supplier_name: string
  status: PurchaseOrderStatus
  currency: string
  reference: string | null
  lines: PurchaseOrderLine[]
  created_at: string
  updated_at: string
}

export interface PurchaseOrderSummary {
  id: string
  supplier_id: string
  supplier_name: string
  status: PurchaseOrderStatus
  currency: string
  reference: string | null
  line_count: number
  created_at: string
  updated_at: string
}

export interface ReceiptLineResult {
  variant_id: string
  quantity: DecimalString
  movement_id: string
  on_hand: DecimalString
  outstanding_quantity: DecimalString
}

export interface ReceiptResult {
  id: string
  order_id: string
  warehouse_id: string
  order_status: PurchaseOrderStatus
  lines: ReceiptLineResult[]
  created_at: string
}

export type SalesOrderStatus =
  | 'draft'
  | 'confirmed'
  | 'partially_fulfilled'
  | 'fulfilled'
  | 'cancelled'

export interface SalesOrderLine {
  id: string
  variant_id: string
  sku: string
  ordered_quantity: DecimalString
  unit_price: DecimalString
  fulfilled_quantity: DecimalString
  outstanding_quantity: DecimalString
}

export interface SalesOrder {
  id: string
  customer_id: string
  customer_name: string
  status: SalesOrderStatus
  currency: string
  reference: string | null
  lines: SalesOrderLine[]
  created_at: string
  updated_at: string
}

export interface SalesOrderSummary {
  id: string
  customer_id: string
  customer_name: string
  status: SalesOrderStatus
  currency: string
  reference: string | null
  line_count: number
  created_at: string
  updated_at: string
}

export interface FulfillmentLineResult {
  variant_id: string
  quantity: DecimalString
  movement_id: string
  on_hand: DecimalString
  outstanding_quantity: DecimalString
}

export interface FulfillmentResult {
  id: string
  order_id: string
  warehouse_id: string
  order_status: SalesOrderStatus
  lines: FulfillmentLineResult[]
  created_at: string
}
// --- Analytics (Phase 6) ---

export interface OnHandByUnit {
  unit_code: string
  total_on_hand: DecimalString
}

export interface EstimatedStockValue {
  amount: DecimalString
  currency: string
  label: string
}

export interface MovementTrendPoint {
  date: string
  inbound: DecimalString
  outbound: DecimalString
}

export interface WarehouseBreakdownItem {
  warehouse_id: string
  code: string
  sku_count_with_stock: number
  on_hand_by_unit: OnHandByUnit[]
  estimated_value: DecimalString
}

export interface DashboardSummary {
  total_active_skus: number
  on_hand_by_unit: OnHandByUnit[]
  estimated_stock_value: EstimatedStockValue
  low_stock_count: number
  out_of_stock_count: number
  movement_trend: MovementTrendPoint[]
  recent_movements: StockMovement[]
  warehouse_breakdown: WarehouseBreakdownItem[]
}
// --- CSV import (Phase 6) ---

export interface ImportRowError {
  code: string
  message: string
  field?: string | null
}

export interface ImportRowResult {
  /** Spreadsheet-style: the header occupies row 1, first data row is row 2. */
  row_number: number
  status: 'valid' | 'invalid'
  /** Valid rows only: "create" | "update". */
  action?: 'create' | 'update' | null
  errors: ImportRowError[]
}

export interface ImportPreviewCounts {
  valid: number
  invalid: number
}

export interface ImportPreviewResponse {
  job_id: string
  filename: string
  total_rows: number
  rows: ImportRowResult[]
  counts: ImportPreviewCounts
}

export interface ImportCommitCounts {
  created: number
  updated: number
  skipped: number
  failed: number
}

export type ImportJobStatus = 'validating' | 'rejected' | 'validated' | 'committed' | 'failed'

export interface ImportJob {
  id: string
  filename: string
  status: ImportJobStatus
  total_rows: number
  /** validated jobs carry {valid, invalid}; committed jobs {created, updated, skipped, failed}. */
  counts: Record<string, number>
  actor_id: string
  created_at: string
  updated_at: string
  committed_at?: string | null
}

export interface ImportJobDetail extends ImportJob {
  validation_results: ImportRowResult[]
}

export interface ImportCommitResponse {
  counts: ImportCommitCounts
  job: ImportJob
}

// --- Team, invitations, audit, platform admin (Phase 6.6) ---

export interface Member {
  user_id: string
  email: string
  role: Role
  status: string
  created_at: string
}

export interface Invitation {
  id: string
  email: string
  role: Role
  expires_at: string
  used_at: string | null
  created_at: string
  /** Development-only affordance; never present in production responses. */
  token: string | null
}

export interface AuditLogEntry {
  id: string
  actor_id: string | null
  actor_email: string | null
  action: string
  entity_type: string
  entity_id: string | null
  metadata: Record<string, unknown>
  occurred_at: string
}

export interface AdminOrganization {
  id: string
  name: string
  slug: string
  status: string
  member_count: number
  created_at: string
}