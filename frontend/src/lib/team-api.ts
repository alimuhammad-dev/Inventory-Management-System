/**
 * Typed team/organization/audit API layer (Phase 6.6). Every function goes
 * through the shared apiFetch wrapper (auth/CSRF/organization headers, error
 * envelope decoding). The server remains the single rule source.
 */

import { apiFetch } from '@/lib/api-client'
import { withQuery } from '@/lib/catalog-api'
import type { AuditLogEntry, Invitation, Member, Organization, Page, Role } from '@/types/api'

// --- Members ---

export function listMembers(
  organizationId: string,
  params: { limit?: number; offset?: number } = {},
): Promise<Page<Member>> {
  return apiFetch<Page<Member>>(withQuery(`/organizations/${organizationId}/members`, params))
}

export function updateMemberRole(organizationId: string, userId: string, role: Role): Promise<Member> {
  return apiFetch<Member>(`/organizations/${organizationId}/members/${userId}`, {
    method: 'PATCH',
    body: { role },
  })
}

export function removeMember(organizationId: string, userId: string): Promise<void> {
  return apiFetch<void>(`/organizations/${organizationId}/members/${userId}`, { method: 'DELETE' })
}

// --- Invitations ---

export function createInvitation(
  organizationId: string,
  payload: { email: string; role: Role },
): Promise<Invitation> {
  return apiFetch<Invitation>(`/organizations/${organizationId}/invitations`, {
    method: 'POST',
    body: payload,
  })
}

export function listInvitations(
  organizationId: string,
  params: { limit?: number; offset?: number } = {},
): Promise<Page<Invitation>> {
  return apiFetch<Page<Invitation>>(withQuery(`/organizations/${organizationId}/invitations`, params))
}

export function cancelInvitation(organizationId: string, invitationId: string): Promise<void> {
  return apiFetch<void>(`/organizations/${organizationId}/invitations/${invitationId}`, {
    method: 'DELETE',
  })
}

// --- Organization profile ---

export function getOrganization(organizationId: string): Promise<Organization> {
  return apiFetch<Organization>(`/organizations/${organizationId}`)
}

export function updateOrganization(
  organizationId: string,
  payload: { name?: string; industry?: string | null; currency?: string; timezone?: string },
): Promise<Organization> {
  return apiFetch<Organization>(`/organizations/${organizationId}`, { method: 'PATCH', body: payload })
}

// --- Audit (tenant-scoped read; the trail is append-only) ---

export interface AuditLogParams {
  actorId?: string
  action?: string
  entityType?: string
  entityId?: string
  from?: string
  to?: string
  limit?: number
  offset?: number
}

export function listAuditLogs(params: AuditLogParams = {}): Promise<Page<AuditLogEntry>> {
  return apiFetch<Page<AuditLogEntry>>(withQuery('/audit-logs', params))
}