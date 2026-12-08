/**
 * Typed orders API layer (Phase 5). Receive and fulfill mutate stock and
 * carry a client-generated Idempotency-Key header (design D2) — one fresh
 * key per submission attempt. Quantities and costs stay DecimalString end
 * to end — never coerced.
 */

import { apiFetch } from '@/lib/api-client'
import { withQuery } from '@/lib/catalog-api'
import type {
  FulfillmentResult,
  Page,
  PurchaseOrder,
  PurchaseOrderSummary,
  ReceiptResult,
  SalesOrder,
  SalesOrderSummary,
} from '@/types/api'

// --- Purchase orders ---

export interface PurchaseOrderListParams {
  status?: string
  supplierId?: string
  limit?: number
  offset?: number
}

export function listPurchaseOrders(
  params: PurchaseOrderListParams = {},
): Promise<Page<PurchaseOrderSummary>> {
  return apiFetch<Page<PurchaseOrderSummary>>(withQuery('/purchase-orders', params))
}

export function getPurchaseOrder(id: string): Promise<PurchaseOrder> {
  return apiFetch<PurchaseOrder>(`/purchase-orders/${id}`)
}

export interface PurchaseOrderLineInput {
  variant_id: string
  ordered_quantity: string
  unit_cost: string
}

export function createPurchaseOrder(payload: {
  supplier_id: string
  reference?: string | null
  lines: PurchaseOrderLineInput[]
}): Promise<PurchaseOrder> {
  return apiFetch<PurchaseOrder>('/purchase-orders', { method: 'POST', body: payload })
}

export function submitPurchaseOrder(id: string): Promise<PurchaseOrder> {
  return apiFetch<PurchaseOrder>(`/purchase-orders/${id}/submit`, { method: 'POST' })
}

export function cancelPurchaseOrder(id: string): Promise<PurchaseOrder> {
  return apiFetch<PurchaseOrder>(`/purchase-orders/${id}/cancel`, { method: 'POST' })
}

export interface ReceiveLineInput {
  variant_id: string
  quantity: string
}

export function receiveGoods(
  orderId: string,
  payload: { warehouse_id: string; lines: ReceiveLineInput[] },
  idempotencyKey: string,
): Promise<ReceiptResult> {
  return apiFetch<ReceiptResult>(`/purchase-orders/${orderId}/receive`, {
    method: 'POST',
    body: payload,
    headers: { 'Idempotency-Key': idempotencyKey },
  })
}

// --- Sales orders ---

export interface SalesOrderListParams {
  status?: string
  customerId?: string
  limit?: number
  offset?: number
}

export function listSalesOrders(params: SalesOrderListParams = {}): Promise<Page<SalesOrderSummary>> {
  return apiFetch<Page<SalesOrderSummary>>(withQuery('/sales-orders', params))
}

export function getSalesOrder(id: string): Promise<SalesOrder> {
  return apiFetch<SalesOrder>(`/sales-orders/${id}`)
}

export interface SalesOrderLineInput {
  variant_id: string
  ordered_quantity: string
  unit_price: string
}

export function createSalesOrder(payload: {
  customer_id: string
  reference?: string | null
  lines: SalesOrderLineInput[]
}): Promise<SalesOrder> {
  return apiFetch<SalesOrder>('/sales-orders', { method: 'POST', body: payload })
}

export function confirmSalesOrder(id: string): Promise<SalesOrder> {
  return apiFetch<SalesOrder>(`/sales-orders/${id}/confirm`, { method: 'POST' })
}

export function cancelSalesOrder(id: string): Promise<SalesOrder> {
  return apiFetch<SalesOrder>(`/sales-orders/${id}/cancel`, { method: 'POST' })
}

export interface FulfillLineInput {
  variant_id: string
  quantity: string
}

export function fulfillSalesOrder(
  orderId: string,
  payload: { warehouse_id: string; lines: FulfillLineInput[] },
  idempotencyKey: string,
): Promise<FulfillmentResult> {
  return apiFetch<FulfillmentResult>(`/sales-orders/${orderId}/fulfill`, {
    method: 'POST',
    body: payload,
    headers: { 'Idempotency-Key': idempotencyKey },
  })
}