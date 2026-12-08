/**
 * Single fetch wrapper for the InventoryOS API.
 *
 * - Attaches `Authorization: Bearer <access token>`; the access token lives in
 *   memory ONLY and is never persisted to localStorage (spec §5.1.1(9)). It is
 *   rebuilt from the HttpOnly refresh cookie via POST /auth/refresh on reload.
 * - Attaches `X-Organization-Id` from the active-organization store (only the
 *   organization ID is persisted, in localStorage).
 * - Attaches `X-CSRF-Token` (double-submit) on mutations, read from the
 *   non-HttpOnly `csrf_token` cookie set by the backend.
 * - Decodes the backend error envelope into a typed `ApiError`.
 * - On 401 with an expired token: single-flight refresh, then retry exactly once.
 * - Response bodies are returned as parsed JSON WITHOUT any numeric coercion:
 *   money/quantity fields are JSON strings (design D8) and must remain strings.
 */

import type { ApiErrorDetail } from '@/types/api'

const API_BASE = '/api/v1'
const CSRF_COOKIE_NAME = 'csrf_token'
const ORG_STORAGE_KEY = 'inventoryos.organization_id'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string
  readonly details: ApiErrorDetail[]

  constructor(
    status: number,
    code: string,
    message: string,
    requestId = '',
    details: ApiErrorDetail[] = [],
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.details = details
  }
}

// --- access token (memory only — never localStorage) ---

let accessToken: string | null = null

export function getAccessToken(): string | null {
  return accessToken
}

export function setAccessToken(token: string | null): void {
  accessToken = token
}

// --- active organization (only the ID is persisted) ---

export function getActiveOrganizationId(): string | null {
  try {
    return localStorage.getItem(ORG_STORAGE_KEY)
  } catch {
    return null
  }
}

export function setActiveOrganizationId(id: string | null): void {
  try {
    if (id) {
      localStorage.setItem(ORG_STORAGE_KEY, id)
    } else {
      localStorage.removeItem(ORG_STORAGE_KEY)
    }
  } catch {
    // storage unavailable (e.g. private mode) — stay session-scoped
  }
}

// --- CSRF cookie (non-HttpOnly, path=/) ---

function readCsrfCookie(): string | null {
  const match = document.cookie
    .split('; ')
    .find((entry) => entry.startsWith(`${CSRF_COOKIE_NAME}=`))
  return match ? decodeURIComponent(match.slice(CSRF_COOKIE_NAME.length + 1)) : null
}

// --- session-end notifications (401 that survives a refresh retry) ---

type SessionEndListener = () => void
const sessionEndListeners = new Set<SessionEndListener>()

export function onSessionEnd(listener: SessionEndListener): () => void {
  sessionEndListeners.add(listener)
  return () => {
    sessionEndListeners.delete(listener)
  }
}

function notifySessionEnd(): void {
  for (const listener of sessionEndListeners) {
    listener()
  }
}

// --- single-flight refresh ---

let refreshInFlight: Promise<boolean> | null = null

/**
 * Exchange the HttpOnly refresh cookie for a new in-memory access token.
 * Concurrent callers share one in-flight request (single-flight).
 */
export function refreshSession(): Promise<boolean> {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      const csrf = readCsrfCookie()
      if (!csrf) {
        return false
      }
      try {
        const response = await fetch(`${API_BASE}/auth/refresh`, {
          method: 'POST',
          headers: { 'X-CSRF-Token': csrf },
        })
        if (!response.ok) {
          return false
        }
        const data = (await response.json()) as { access_token?: string }
        if (!data.access_token) {
          return false
        }
        accessToken = data.access_token
        return true
      } catch {
        return false
      } finally {
        refreshInFlight = null
      }
    })()
  }
  return refreshInFlight
}

// --- main request helper ---

export interface ApiFetchOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'
  body?: unknown
  signal?: AbortSignal
  /** Extra request headers (e.g. Idempotency-Key on stock mutations). */
  headers?: Record<string, string>
  /** Skip the 401 → refresh → retry loop (auth bootstrap paths). */
  noRetryOn401?: boolean
}

export async function apiFetch<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const { method = 'GET', body, signal, headers: extraHeaders, noRetryOn401 } = options

  const execute = (): Promise<Response> => {
    const headers: Record<string, string> = { ...extraHeaders }
    if (accessToken) {
      headers.Authorization = `Bearer ${accessToken}`
    }
    const organizationId = getActiveOrganizationId()
    if (organizationId) {
      headers['X-Organization-Id'] = organizationId
    }
    if (method !== 'GET') {
      const csrf = readCsrfCookie()
      if (csrf) {
        headers['X-CSRF-Token'] = csrf
      }
    }
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json'
    }
    return fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
  }

  let response = await execute()
  const hadToken = accessToken !== null

  if (response.status === 401 && hadToken && !noRetryOn401) {
    const refreshed = await refreshSession()
    if (refreshed) {
      response = await execute()
    }
    if (!refreshed || response.status === 401) {
      accessToken = null
      notifySessionEnd()
    }
  }

  if (response.status === 204) {
    return undefined as T
  }

  if (!response.ok) {
    throw await toApiError(response)
  }

  return (await response.json()) as T
}

async function toApiError(response: Response): Promise<ApiError> {
  let code = 'internal_error'
  let message = 'Something went wrong. Please try again.'
  let requestId = ''
  let details: ApiErrorDetail[] = []
  try {
    const payload = (await response.json()) as {
      error?: {
        code?: string
        message?: string
        request_id?: string
        details?: ApiErrorDetail[]
      }
    }
    if (payload?.error) {
      code = payload.error.code ?? code
      message = payload.error.message ?? message
      requestId = payload.error.request_id ?? requestId
      details = payload.error.details ?? details
    }
  } catch {
    // non-JSON error body (e.g. backend unreachable) — keep the fallback message
  }
  return new ApiError(response.status, code, message, requestId, details)
}
// --- multipart upload (CSV import preview) ---

/**
 * POST a single file as multipart/form-data. The browser sets the
 * Content-Type (boundary included) — it must NOT be set manually. Auth,
 * organization, and CSRF headers mirror `apiFetch`; the server remains the
 * enforcer for file type/size limits (tasks.md §6.4).
 */
export async function apiUpload<T>(path: string, file: File, signal?: AbortSignal): Promise<T> {
  const execute = (): Promise<Response> => {
    const headers: Record<string, string> = {}
    if (accessToken) {
      headers.Authorization = `Bearer ${accessToken}`
    }
    const organizationId = getActiveOrganizationId()
    if (organizationId) {
      headers['X-Organization-Id'] = organizationId
    }
    const csrf = readCsrfCookie()
    if (csrf) {
      headers['X-CSRF-Token'] = csrf
    }
    const form = new FormData()
    form.append('file', file)
    return fetch(`${API_BASE}${path}`, { method: 'POST', headers, body: form, signal })
  }

  let response = await execute()
  const hadToken = accessToken !== null

  if (response.status === 401 && hadToken) {
    const refreshed = await refreshSession()
    if (refreshed) {
      response = await execute()
    }
    if (!refreshed || response.status === 401) {
      accessToken = null
      notifySessionEnd()
    }
  }

  if (!response.ok) {
    throw await toApiError(response)
  }

  return (await response.json()) as T
}