/**
 * Typed platform-admin API layer (Phase 6.6). Platform endpoints use separate
 * explicit authorization — the user-scoped is_platform_admin flag, never
 * tenant roles (design §2.2.2.12).
 */

import { apiFetch } from '@/lib/api-client'
import { withQuery } from '@/lib/catalog-api'
import type { AdminOrganization, Page } from '@/types/api'

export function listAdminOrganizations(
  params: { status?: string; limit?: number; offset?: number } = {},
): Promise<Page<AdminOrganization>> {
  return apiFetch<Page<AdminOrganization>>(withQuery('/admin/organizations', params))
}

export function suspendOrganization(organizationId: string): Promise<{ status: string }> {
  return apiFetch<{ status: string }>(`/admin/organizations/${organizationId}/suspend`, {
    method: 'POST',
  })
}

export function reactivateOrganization(organizationId: string): Promise<{ status: string }> {
  return apiFetch<{ status: string }>(`/admin/organizations/${organizationId}/reactivate`, {
    method: 'POST',
  })
}