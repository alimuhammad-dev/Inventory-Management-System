import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

import {
  apiFetch,
  getActiveOrganizationId,
  onSessionEnd,
  refreshSession,
  setActiveOrganizationId,
  setAccessToken,
} from '@/lib/api-client'
import type { AuthResponse, MeResponse, Membership, User } from '@/types/api'

type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated'

interface AuthContextValue {
  status: AuthStatus
  user: User | null
  memberships: Membership[]
  isPlatformAdmin: boolean
  login: (email: string, password: string) => Promise<Membership[]>
  register: (email: string, password: string) => Promise<Membership[]>
  logout: () => Promise<void>
  reloadMemberships: () => Promise<Membership[]>
}

const AuthContext = createContext<AuthContextValue | null>(null)

function fetchMe(): Promise<MeResponse> {
  return apiFetch<MeResponse>('/auth/me')
}

/**
 * Seed the active-organization store with the first membership when empty.
 * apiFetch reads the store at request time, so without this a tenant-scoped
 * query mounted alongside the shell (e.g. the dashboard, the /app index
 * route) could fire before the shell's persist effect runs and miss the
 * X-Organization-Id header. An explicit selection is never overridden.
 */
function ensureActiveOrganization(memberships: Membership[]): void {
  if (memberships.length === 0 || getActiveOrganizationId()) {
    return
  }
  setActiveOrganizationId(memberships[0].organization_id)
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [user, setUser] = useState<User | null>(null)
  const [memberships, setMemberships] = useState<Membership[]>([])
  const [isPlatformAdmin, setIsPlatformAdmin] = useState(false)

  useEffect(() => {
    let cancelled = false

    // Bootstrap: rebuild the in-memory access token from the HttpOnly refresh
    // cookie (page reloads lose memory; the cookie survives), then resolve identity.
    const bootstrap = async (): Promise<void> => {
      const refreshed = await refreshSession()
      if (cancelled) return
      if (!refreshed) {
        setStatus('unauthenticated')
        return
      }
      try {
        const me = await fetchMe()
        if (cancelled) return
        setUser(me.user)
        setMemberships(me.memberships)
        ensureActiveOrganization(me.memberships)
        setIsPlatformAdmin(me.is_platform_admin)
        setStatus('authenticated')
      } catch {
        if (cancelled) return
        setAccessToken(null)
        setStatus('unauthenticated')
      }
    }
    void bootstrap()

    const unsubscribe = onSessionEnd(() => {
      if (cancelled) return
      setUser(null)
      setMemberships([])
      setActiveOrganizationId(null)
      setIsPlatformAdmin(false)
      setStatus('unauthenticated')
    })

    return () => {
      cancelled = true
      unsubscribe()
    }
  }, [])

  const loadSession = useCallback(async (auth: AuthResponse): Promise<Membership[]> => {
    setAccessToken(auth.access_token)
    const me = await fetchMe()
    setUser(me.user)
    setMemberships(me.memberships)
    ensureActiveOrganization(me.memberships)
    setIsPlatformAdmin(me.is_platform_admin)
    setStatus('authenticated')
    return me.memberships
  }, [])

  const login = useCallback(
    async (email: string, password: string): Promise<Membership[]> => {
      const auth = await apiFetch<AuthResponse>('/auth/login', {
        method: 'POST',
        body: { email, password },
      })
      return loadSession(auth)
    },
    [loadSession],
  )

  const register = useCallback(
    async (email: string, password: string): Promise<Membership[]> => {
      const auth = await apiFetch<AuthResponse>('/auth/register', {
        method: 'POST',
        body: { email, password },
      })
      return loadSession(auth)
    },
    [loadSession],
  )

  const reloadMemberships = useCallback(async (): Promise<Membership[]> => {
    const me = await fetchMe()
    setMemberships(me.memberships)
    ensureActiveOrganization(me.memberships)
    return me.memberships
  }, [])

  const logout = useCallback(async (): Promise<void> => {
    try {
      await apiFetch('/auth/logout', { method: 'POST' })
    } catch {
      // the server session may already be gone — clear locally regardless
    }
    setAccessToken(null)
    setActiveOrganizationId(null)
    setUser(null)
    setMemberships([])
    setIsPlatformAdmin(false)
    setStatus('unauthenticated')
  }, [])

  const value = useMemo(
    () => ({ status, user, memberships, isPlatformAdmin, login, register, logout, reloadMemberships }),
    [status, user, memberships, isPlatformAdmin, login, register, logout, reloadMemberships],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext)
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider')
  }
  return context
}