/**
 * Typed inventory API layer (Phase 4). Stock mutations carry a
 * client-generated Idempotency-Key header (design D2) — one fresh key per
 * submission attempt. Quantities stay DecimalString end to end.
 */

import { apiFetch } from '@/lib/api-client'
import { withQuery } from '@/lib/catalog-api'
import type {
  AdjustmentResult,
  InventoryLevel,
  Page,
  StockMovement,
  TransferResult,
} from '@/types/api'

// --- Reads ---

export interface LevelListParams {
  warehouseId?: string
  productId?: string
  variantId?: string
  lowStock?: boolean
  limit?: number
  offset?: number
}

export function listLevels(params: LevelListParams = {}): Promise<Page<InventoryLevel>> {
  return apiFetch<Page<InventoryLevel>>(withQuery('/inventory/levels', params))
}

export interface MovementListParams {
  variantId?: string
  warehouseId?: string
  type?: string
  referenceType?: string
  referenceId?: string
  from?: string
  to?: string
  limit?: number
  offset?: number
}

export function listMovements(params: MovementListParams = {}): Promise<Page<StockMovement>> {
  return apiFetch<Page<StockMovement>>(withQuery('/inventory/movements', params))
}

// --- Mutations (Idempotency-Key required) ---

export interface AdjustmentLineInput {
  variant_id: string
  warehouse_id: string
  quantity: string
}

export interface AdjustmentInput {
  reason: string
  reference?: string | null
  lines: AdjustmentLineInput[]
}

export function createAdjustment(payload: AdjustmentInput, idempotencyKey: string): Promise<AdjustmentResult> {
  return apiFetch<AdjustmentResult>('/inventory/adjustments', {
    method: 'POST',
    body: payload,
    headers: { 'Idempotency-Key': idempotencyKey },
  })
}

export interface TransferLineInput {
  variant_id: string
  quantity: string
}

export interface TransferInput {
  source_warehouse_id: string
  destination_warehouse_id: string
  lines: TransferLineInput[]
}

export function createTransfer(payload: TransferInput, idempotencyKey: string): Promise<TransferResult> {
  return apiFetch<TransferResult>('/inventory/transfers', {
    method: 'POST',
    body: payload,
    headers: { 'Idempotency-Key': idempotencyKey },
  })
}