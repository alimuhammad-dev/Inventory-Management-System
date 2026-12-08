/**
 * Typed catalog API layer (Phase 3). Every function goes through the shared
 * apiFetch wrapper (auth/CSRF/organization headers, error envelope decoding).
 * Money stays DecimalString end to end — never coerced.
 */

import { apiFetch } from '@/lib/api-client'
import type {
  AttributeDefinition,
  AttributeDataType,
  Category,
  CategoryTreeNode,
  Page,
  Party,
  Product,
  ProductDetail,
  Unit,
  Variant,
  Warehouse,
} from '@/types/api'

/** Build a query string, skipping empty/undefined values. Shared with the inventory layer. */
export function withQuery(path: string, params: object): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) {
      continue
    }
    if (typeof value === 'string' && value === '') {
      continue
    }
    search.set(key, String(value))
  }
  const query = search.toString()
  return query ? `${path}?${query}` : path
}

// --- Categories ---

export interface CategoryListParams {
  q?: string
  status?: string
  limit?: number
  offset?: number
}

export function listCategories(params: CategoryListParams = {}): Promise<Page<Category>> {
  return apiFetch<Page<Category>>(withQuery('/categories', params))
}

export function categoryTree(): Promise<CategoryTreeNode[]> {
  return apiFetch<CategoryTreeNode[]>('/categories/tree')
}

export function createCategory(payload: { name: string; parent_id?: string | null }): Promise<Category> {
  return apiFetch<Category>('/categories', { method: 'POST', body: payload })
}

export function updateCategory(
  id: string,
  payload: { name?: string; parent_id?: string | null },
): Promise<Category> {
  return apiFetch<Category>(`/categories/${id}`, { method: 'PATCH', body: payload })
}

export function archiveCategory(id: string): Promise<void> {
  return apiFetch<void>(`/categories/${id}/archive`, { method: 'POST' })
}

// --- Attribute definitions ---

export function listAttributeDefinitions(params: {
  category_id?: string
  q?: string
  limit?: number
  offset?: number
}): Promise<Page<AttributeDefinition>> {
  return apiFetch<Page<AttributeDefinition>>(withQuery('/attribute-definitions', params))
}

export function createAttributeDefinition(payload: {
  category_id: string
  key: string
  label: string
  data_type: AttributeDataType
  required: boolean
  options?: string[] | null
}): Promise<AttributeDefinition> {
  return apiFetch<AttributeDefinition>('/attribute-definitions', { method: 'POST', body: payload })
}

export function updateAttributeDefinition(
  id: string,
  payload: { label?: string; required?: boolean; options?: string[] | null },
): Promise<AttributeDefinition> {
  return apiFetch<AttributeDefinition>(`/attribute-definitions/${id}`, { method: 'PATCH', body: payload })
}

export function archiveAttributeDefinition(id: string): Promise<void> {
  return apiFetch<void>(`/attribute-definitions/${id}/archive`, { method: 'POST' })
}

// --- Units ---

export function listUnits(params: { q?: string; limit?: number; offset?: number } = {}): Promise<Page<Unit>> {
  return apiFetch<Page<Unit>>(withQuery('/units', params))
}

export function createUnit(payload: { code: string; name: string; precision: number }): Promise<Unit> {
  return apiFetch<Unit>('/units', { method: 'POST', body: payload })
}

export function updateUnit(id: string, payload: { name?: string; precision?: number }): Promise<Unit> {
  return apiFetch<Unit>(`/units/${id}`, { method: 'PATCH', body: payload })
}

// --- Products ---

export interface ProductListParams {
  q?: string
  category_id?: string
  status?: string
  limit?: number
  offset?: number
}

export function listProducts(params: ProductListParams = {}): Promise<Page<Product>> {
  return apiFetch<Page<Product>>(withQuery('/products', params))
}

export function getProduct(id: string): Promise<ProductDetail> {
  return apiFetch<ProductDetail>(`/products/${id}`)
}

export interface VariantInput {
  sku: string
  barcode?: string | null
  unit_id: string
  cost_price: string
  sale_price: string
}

export function createProduct(payload: {
  category_id: string
  name: string
  description?: string | null
  attributes: Record<string, unknown>
  variants: VariantInput[]
}): Promise<ProductDetail> {
  return apiFetch<ProductDetail>('/products', { method: 'POST', body: payload })
}

export function updateProduct(
  id: string,
  payload: { name?: string; description?: string | null; attributes?: Record<string, unknown> },
): Promise<ProductDetail> {
  return apiFetch<ProductDetail>(`/products/${id}`, { method: 'PATCH', body: payload })
}

export function archiveProduct(id: string): Promise<void> {
  return apiFetch<void>(`/products/${id}/archive`, { method: 'POST' })
}

// --- Variants ---

export function addVariant(productId: string, payload: VariantInput): Promise<Variant> {
  return apiFetch<Variant>(`/products/${productId}/variants`, { method: 'POST', body: payload })
}

export function updateVariant(
  id: string,
  payload: Partial<{ sku: string; barcode: string | null; unit_id: string; cost_price: string; sale_price: string }>,
): Promise<Variant> {
  return apiFetch<Variant>(`/variants/${id}`, { method: 'PATCH', body: payload })
}

export function archiveVariant(id: string): Promise<void> {
  return apiFetch<void>(`/variants/${id}/archive`, { method: 'POST' })
}

// --- Parties (suppliers, customers) ---

export interface PartyInput {
  name: string
  email?: string | null
  phone?: string | null
  address?: string | null
}

export function listParties(
  kind: 'suppliers' | 'customers',
  params: { q?: string; status?: string; limit?: number; offset?: number } = {},
): Promise<Page<Party>> {
  return apiFetch<Page<Party>>(withQuery(`/${kind}`, params))
}

export function createParty(kind: 'suppliers' | 'customers', payload: PartyInput): Promise<Party> {
  return apiFetch<Party>(`/${kind}`, { method: 'POST', body: payload })
}

export function updateParty(kind: 'suppliers' | 'customers', id: string, payload: Partial<PartyInput>): Promise<Party> {
  return apiFetch<Party>(`/${kind}/${id}`, { method: 'PATCH', body: payload })
}

export function archiveParty(kind: 'suppliers' | 'customers', id: string): Promise<void> {
  return apiFetch<void>(`/${kind}/${id}/archive`, { method: 'POST' })
}

// --- Warehouses ---

export function listWarehouses(
  params: { q?: string; status?: string; limit?: number; offset?: number } = {},
): Promise<Page<Warehouse>> {
  return apiFetch<Page<Warehouse>>(withQuery('/warehouses', params))
}

export function createWarehouse(payload: { code: string; name: string; address?: string | null }): Promise<Warehouse> {
  return apiFetch<Warehouse>('/warehouses', { method: 'POST', body: payload })
}

export function updateWarehouse(
  id: string,
  payload: Partial<{ code: string; name: string; address: string | null }>,
): Promise<Warehouse> {
  return apiFetch<Warehouse>(`/warehouses/${id}`, { method: 'PATCH', body: payload })
}

export function archiveWarehouse(id: string): Promise<void> {
  return apiFetch<void>(`/warehouses/${id}/archive`, { method: 'POST' })
}