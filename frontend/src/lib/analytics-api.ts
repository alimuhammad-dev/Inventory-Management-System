/**
 * Typed analytics API layer (Phase 6). Read-only dashboard aggregations;
 * DecimalString values stay strings end to end (design D8).
 */

import { apiFetch } from '@/lib/api-client'
import { withQuery } from '@/lib/catalog-api'
import type { DashboardSummary, InventoryLevel, Page } from '@/types/api'

export interface DashboardSummaryParams {
  from?: string
  to?: string
  warehouseId?: string
}

export function getDashboardSummary(params: DashboardSummaryParams = {}): Promise<DashboardSummary> {
  return apiFetch<DashboardSummary>(withQuery('/dashboard/summary', params))
}

export interface LowStockParams {
  warehouseId?: string
  limit?: number
  offset?: number
}

export function listLowStock(params: LowStockParams = {}): Promise<Page<InventoryLevel>> {
  return apiFetch<Page<InventoryLevel>>(withQuery('/analytics/low-stock', params))
}