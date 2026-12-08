import {
  Boxes,
  FolderTree,
  Layers,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  Package,
  PanelLeftClose,
  PanelLeftOpen,
  ReceiptText,
  ScrollText,
  Settings,
  Shield,
  ShoppingCart,
  Sun,
  Truck,
  Upload,
  UserCog,
  Users,
  Warehouse,
  X,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { createContext, useContext, useEffect, useRef, useState } from 'react'

import { Navigate, NavLink, Outlet, useMatches } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select-native'
import { useAuth } from '@/hooks/use-auth'
import { useTheme } from '@/hooks/use-theme'
import { getActiveOrganizationId, setActiveOrganizationId } from '@/lib/api-client'
import { trapTab } from '@/lib/focus-trap'
import { cn } from '@/lib/utils'

const SIDEBAR_STORAGE_KEY = 'inventoryos.sidebar_collapsed'

interface ShellContextValue {
  organizationId: string
  organizationName: string
  role: string
}

const ShellContext = createContext<ShellContextValue | null>(null)

export function useShell(): ShellContextValue {
  const context = useContext(ShellContext)
  if (!context) {
    throw new Error('useShell must be used within AppShell')
  }
  return context
}

interface RouteHandle {
  crumb?: string
}

function resolveInitialOrganization(membershipIds: string[]): string {
  const stored = getActiveOrganizationId()
  if (stored && membershipIds.includes(stored)) {
    return stored
  }
  return membershipIds[0] ?? ''
}

const NAV_ITEMS: {
  to: string
  end?: boolean
  icon: LucideIcon
  label: string
  /** UX-level visibility only — the server remains the enforcer. */
  roles?: string[]
  /** Platform-admin-only destinations, independent of organization role. */
  platformAdminOnly?: boolean
}[] = [
  { to: '/app', end: true, icon: LayoutDashboard, label: 'Home' },
  { to: '/app/products', icon: Package, label: 'Products' },
  { to: '/app/inventory', icon: Layers, label: 'Inventory' },
  { to: '/app/categories', icon: FolderTree, label: 'Categories' },
  { to: '/app/warehouses', icon: Warehouse, label: 'Warehouses' },
  { to: '/app/suppliers', icon: Truck, label: 'Suppliers' },
  { to: '/app/customers', icon: Users, label: 'Customers' },
  { to: '/app/purchase-orders', icon: ShoppingCart, label: 'Purchase orders' },
  { to: '/app/sales-orders', icon: ReceiptText, label: 'Sales orders' },
  {
    to: '/app/imports',
    icon: Upload,
    label: 'Import',
    roles: ['owner', 'inventory_manager'],
  },
  { to: '/app/team', icon: UserCog, label: 'Team', roles: ['owner'] },
  { to: '/app/settings', icon: Settings, label: 'Settings', roles: ['owner'] },
  {
    to: '/app/audit',
    icon: ScrollText,
    label: 'Audit log',
    roles: ['owner', 'inventory_manager'],
  },
  { to: '/app/admin', icon: Shield, label: 'Platform admin', platformAdminOnly: true },
]

function ShellNavLink({
  to,
  end,
  collapsed,
  icon: Icon,
  label,
  onNavigate,
}: {
  to: string
  end?: boolean
  collapsed: boolean
  icon: LucideIcon
  label: string
  /** Closes the mobile drawer after a navigation (modal dismiss). */
  onNavigate?: () => void
}) {
  return (
    <NavLink
      to={to}
      end={end}
      title={collapsed ? label : undefined}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          'hover:bg-sidebar-accent hover:text-sidebar-accent-foreground flex items-center gap-2 rounded-md',
          'px-2 py-1.5 text-sm',
          isActive && 'bg-sidebar-accent text-sidebar-accent-foreground font-medium',
          collapsed && 'justify-center',
        )
      }
    >
      <Icon className="size-4" aria-hidden="true" />
      {!collapsed && <span>{label}</span>}
    </NavLink>
  )
}

export function AppShell() {
  const { user, memberships, isPlatformAdmin, logout } = useAuth()
  const matches = useMatches()
  const { theme, toggleTheme } = useTheme()

  const [organizationId, setOrganizationIdState] = useState<string>(() =>
    resolveInitialOrganization(memberships.map((m) => m.organization_id)),
  )
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(SIDEBAR_STORAGE_KEY) === '1'
    } catch {
      return false
    }
  })
  const [navOpen, setNavOpen] = useState(false)
  const drawerRef = useRef<HTMLElement>(null)
  const menuButtonRef = useRef<HTMLButtonElement>(null)

  // Persist the selection (only the organization ID is stored, never tokens).
  useEffect(() => {
    if (organizationId) {
      setActiveOrganizationId(organizationId)
    }
  }, [organizationId])

  // Keep the selection valid when memberships change (e.g. after a reload).
  useEffect(() => {
    const ids = memberships.map((m) => m.organization_id)
    if (organizationId && !ids.includes(organizationId)) {
      // Persist here too — the fallback must reach localStorage before the
      // refetch, exactly like an explicit switch (see selectOrganization).
      setActiveOrganizationId(ids[0] ?? null)
      setOrganizationIdState(ids[0] ?? '')
    }
  }, [memberships, organizationId])

  const selectOrganization = (id: string): void => {
    // Persist BEFORE the state update: child page query effects run before
    // this component's effects (React runs child effects first), and the
    // post-switch refetch reads the active organization from localStorage —
    // it must already see the new tenant (tenant-switch e2e caught the race
    // where the first refetch queried the previous tenant).
    setActiveOrganizationId(id)
    setOrganizationIdState(id)
  }

  // Mobile drawer focus management (keyboard navigation, tasks.md §6.7):
  // focus moves into the drawer on open, Tab is trapped inside, Escape
  // closes, and focus returns to the hamburger button on close.
  useEffect(() => {
    if (!navOpen) {
      return
    }
    const drawer = drawerRef.current
    const focusTarget = drawer?.querySelector<HTMLElement>('nav a') ?? drawer
    focusTarget?.focus()
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        setNavOpen(false)
      } else if (event.key === 'Tab' && drawer) {
        trapTab(drawer, event)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      menuButtonRef.current?.focus()
    }
  }, [navOpen])

  const toggleCollapsed = (): void => {
    setCollapsed((previous) => {
      const next = !previous
      try {
        localStorage.setItem(SIDEBAR_STORAGE_KEY, next ? '1' : '0')
      } catch {
        // storage unavailable — keep the toggle session-scoped
      }
      return next
    })
  }

  // The shell renders only after identity AND organization resolve.
  if (memberships.length === 0) {
    return <Navigate to="/onboarding" replace />
  }
  const membership = memberships.find((m) => m.organization_id === organizationId)
  if (!membership) {
    return null
  }

  // UX-level visibility only — the server remains the enforcer.
  const visibleNavItems = NAV_ITEMS.filter((item) =>
    item.platformAdminOnly
      ? isPlatformAdmin
      : !item.roles || item.roles.includes(membership.role),
  )

  const crumbs = matches
    .map((match) => (match.handle as RouteHandle | undefined)?.crumb)
    .filter((crumb): crumb is string => Boolean(crumb))

  return (
    <ShellContext.Provider
      value={{
        organizationId: membership.organization_id,
        organizationName: membership.organization_name,
        role: membership.role,
      }}
    >
      <a
        href="#main-content"
        className={cn(
          'sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50',
          'focus:rounded-md focus:border focus:bg-background focus:px-3 focus:py-2 focus:text-sm',
        )}
      >
        Skip to main content
      </a>
      <div className="bg-background flex min-h-screen">
        <aside
          className={cn(
            'border-r bg-sidebar text-sidebar-foreground hidden flex-col transition-all sm:flex',
            collapsed ? 'w-14' : 'w-60',
          )}
        >
          <div className="flex h-12 items-center justify-between px-2">
            {!collapsed && (
              <div className="flex items-center gap-2 px-2 font-semibold">
                <Boxes className="size-4" aria-hidden="true" />
                InventoryOS
              </div>
            )}
            <Button variant="ghost" size="icon" onClick={toggleCollapsed} aria-label="Toggle sidebar">
              {collapsed ? (
                <PanelLeftOpen className="size-4" aria-hidden="true" />
              ) : (
                <PanelLeftClose className="size-4" aria-hidden="true" />
              )}
            </Button>
          </div>

          <div className={cn('px-2', collapsed && 'px-1')}>
            {collapsed ? (
              <div className="flex justify-center" title={membership.organization_name}>
                <span
                  className={cn(
                    'bg-sidebar-accent flex size-8 items-center justify-center rounded-md',
                    'text-sm font-semibold',
                  )}
                >
                  {membership.organization_name.charAt(0).toUpperCase()}
                </span>
              </div>
            ) : (
              <Select
                aria-label="Organization"
                value={membership.organization_id}
                onChange={(event) => selectOrganization(event.target.value)}
              >
                {memberships.map((m) => (
                  <option key={m.organization_id} value={m.organization_id}>
                    {m.organization_name}
                  </option>
                ))}
              </Select>
            )}
          </div>

          <nav aria-label="Main navigation" className="mt-4 flex flex-col gap-1 px-2">
            {visibleNavItems.map((item) => (
              <ShellNavLink
                key={item.to}
                to={item.to}
                end={item.end}
                collapsed={collapsed}
                icon={item.icon}
                label={item.label}
              />
            ))}
          </nav>

          <div className="border-t mt-auto px-2 py-2">
            {!collapsed && (
              <p className="text-muted-foreground truncate px-2 pb-1 text-xs" title={user?.email}>
                {user?.email}
              </p>
            )}
            <Button
              variant="ghost"
              size="sm"
              className={cn('w-full justify-start', collapsed && 'justify-center px-2')}
              onClick={() => void logout()}
            >
              <LogOut className="size-4" aria-hidden="true" />
              {!collapsed && <span>Sign out</span>}
            </Button>
          </div>
        </aside>

        {navOpen && (
          <>
            <div
              className="fixed inset-0 z-40 bg-black/50 sm:hidden"
              onClick={() => setNavOpen(false)}
            />
            <aside
              id="mobile-navigation"
              ref={drawerRef}
              role="dialog"
              aria-modal="true"
              aria-label="Main navigation"
              tabIndex={-1}
              className={cn(
                'fixed inset-y-0 left-0 z-50 flex w-64 flex-col border-r bg-sidebar',
                'text-sidebar-foreground sm:hidden',
              )}
            >
              <div className="flex h-12 items-center justify-between px-2">
                <div className="flex items-center gap-2 px-2 font-semibold">
                  <Boxes className="size-4" aria-hidden="true" />
                  InventoryOS
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => setNavOpen(false)}
                  aria-label="Close navigation"
                >
                  <X className="size-4" aria-hidden="true" />
                </Button>
              </div>

              <div className="px-2">
                <Select
                  aria-label="Organization"
                  value={membership.organization_id}
                  onChange={(event) => selectOrganization(event.target.value)}
                >
                  {memberships.map((m) => (
                    <option key={m.organization_id} value={m.organization_id}>
                      {m.organization_name}
                    </option>
                  ))}
                </Select>
              </div>

              <nav aria-label="Main navigation" className="mt-4 flex flex-col gap-1 px-2">
                {visibleNavItems.map((item) => (
                  <ShellNavLink
                    key={item.to}
                    to={item.to}
                    end={item.end}
                    collapsed={false}
                    icon={item.icon}
                    label={item.label}
                    onNavigate={() => setNavOpen(false)}
                  />
                ))}
              </nav>

              <div className="border-t mt-auto px-2 py-2">
                <p className="text-muted-foreground truncate px-2 pb-1 text-xs" title={user?.email}>
                  {user?.email}
                </p>
                <Button
                  variant="ghost"
                  size="sm"
                  className="w-full justify-start"
                  onClick={() => void logout()}
                >
                  <LogOut className="size-4" aria-hidden="true" />
                  <span>Sign out</span>
                </Button>
              </div>
            </aside>
          </>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="border-b flex h-12 items-center gap-2 px-4 text-sm">
            <Button
              ref={menuButtonRef}
              variant="ghost"
              size="icon"
              className="sm:hidden"
              onClick={() => setNavOpen(true)}
              aria-label="Open navigation"
              aria-expanded={navOpen}
              aria-controls="mobile-navigation"
            >
              <Menu className="size-4" aria-hidden="true" />
            </Button>
            {crumbs.map((crumb, index) => (
              <span key={`${crumb}-${index}`} className="flex items-center gap-2">
                {index > 0 && <span className="text-muted-foreground">/</span>}
                <span className={index === crumbs.length - 1 ? 'font-medium' : 'text-muted-foreground'}>
                  {crumb}
                </span>
              </span>
            ))}
            <Button
              variant="ghost"
              size="icon"
              className="ml-auto"
              onClick={toggleTheme}
              aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            >
              {theme === 'dark' ? (
                <Sun className="size-4" aria-hidden="true" />
              ) : (
                <Moon className="size-4" aria-hidden="true" />
              )}
            </Button>
          </header>
          <main id="main-content" tabIndex={-1} className="flex-1 p-4 sm:p-6">
            <Outlet />
          </main>
        </div>
      </div>
    </ShellContext.Provider>
  )
}