import { createBrowserRouter, Navigate, RouterProvider } from 'react-router-dom'
import type { ReactNode } from 'react'

import { ToastProvider } from '@/components/ui/toast'
import { AuthProvider, useAuth } from '@/hooks/use-auth'
import { AppShell } from '@/layouts/app-shell'
import { AdminPage } from '@/pages/admin'
import { AuditPage } from '@/pages/audit'
import { CategoriesPage } from '@/pages/categories'
import { CustomersPage } from '@/pages/customers'
import { DashboardPage } from '@/pages/dashboard'
import { ImportsPage } from '@/pages/imports'
import { InventoryAdjustPage } from '@/pages/inventory-adjust'
import { InventoryBalancesPage } from '@/pages/inventory'
import { InventoryMovementsPage } from '@/pages/inventory-movements'
import { InventoryTransferPage } from '@/pages/inventory-transfer'
import { LandingPage } from '@/pages/landing'
import { LoginPage } from '@/pages/login'
import { NotFoundPage } from '@/pages/not-found'
import { OnboardingPage } from '@/pages/onboarding'
import { ProductDetailPage } from '@/pages/product-detail'
import { ProductFormPage } from '@/pages/product-form'
import { ProductsPage } from '@/pages/products'
import { PurchaseOrderDetailPage } from '@/pages/purchase-order-detail'
import { PurchaseOrderFormPage } from '@/pages/purchase-order-form'
import { PurchaseOrdersPage } from '@/pages/purchase-orders'
import { RegisterPage } from '@/pages/register'
import { SalesOrderDetailPage } from '@/pages/sales-order-detail'
import { SalesOrderFormPage } from '@/pages/sales-order-form'
import { SalesOrdersPage } from '@/pages/sales-orders'
import { SettingsPage } from '@/pages/settings'
import { SuppliersPage } from '@/pages/suppliers'
import { TeamPage } from '@/pages/team'
import { WarehousesPage } from '@/pages/warehouses'

function FullPageLoading() {
  return (
    <div className="bg-background flex min-h-screen items-center justify-center">
      <p className="text-muted-foreground text-sm">Preparing your session…</p>
    </div>
  )
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth()
  if (status === 'loading') {
    return <FullPageLoading />
  }
  if (status === 'unauthenticated') {
    return <Navigate to="/login" replace />
  }
  return children
}

function RequireUnauth({ children }: { children: ReactNode }) {
  const { status, memberships } = useAuth()
  if (status === 'loading') {
    return <FullPageLoading />
  }
  if (status === 'authenticated') {
    return <Navigate to={memberships.length === 0 ? '/onboarding' : '/app'} replace />
  }
  return children
}

// Data router (not declarative <BrowserRouter>): the shell's breadcrumbs use
// useMatches + route handles, which require a data router in react-router v7.
const router = createBrowserRouter([
  { path: '/', element: <LandingPage /> },
  {
    path: '/login',
    element: (
      <RequireUnauth>
        <LoginPage />
      </RequireUnauth>
    ),
  },
  {
    path: '/register',
    element: (
      <RequireUnauth>
        <RegisterPage />
      </RequireUnauth>
    ),
  },
  {
    path: '/onboarding',
    element: (
      <RequireAuth>
        <OnboardingPage />
      </RequireAuth>
    ),
  },
  {
    path: '/app',
    element: (
      <RequireAuth>
        <AppShell />
      </RequireAuth>
    ),
    children: [
      { index: true, element: <DashboardPage />, handle: { crumb: 'Home' } },
      { path: 'products', element: <ProductsPage />, handle: { crumb: 'Products' } },
      { path: 'products/new', element: <ProductFormPage mode="create" />, handle: { crumb: 'New product' } },
      { path: 'products/:productId', element: <ProductDetailPage />, handle: { crumb: 'Product' } },
      {
        path: 'products/:productId/edit',
        element: <ProductFormPage mode="edit" />,
        handle: { crumb: 'Edit product' },
      },
      { path: 'categories', element: <CategoriesPage />, handle: { crumb: 'Categories' } },
      { path: 'warehouses', element: <WarehousesPage />, handle: { crumb: 'Warehouses' } },
      { path: 'suppliers', element: <SuppliersPage />, handle: { crumb: 'Suppliers' } },
      { path: 'customers', element: <CustomersPage />, handle: { crumb: 'Customers' } },
      { path: 'purchase-orders', element: <PurchaseOrdersPage />, handle: { crumb: 'Purchase orders' } },
      {
        path: 'purchase-orders/new',
        element: <PurchaseOrderFormPage />,
        handle: { crumb: 'New purchase order' },
      },
      {
        path: 'purchase-orders/:orderId',
        element: <PurchaseOrderDetailPage />,
        handle: { crumb: 'Purchase order' },
      },
      { path: 'sales-orders', element: <SalesOrdersPage />, handle: { crumb: 'Sales orders' } },
      {
        path: 'sales-orders/new',
        element: <SalesOrderFormPage />,
        handle: { crumb: 'New sales order' },
      },
      {
        path: 'sales-orders/:orderId',
        element: <SalesOrderDetailPage />,
        handle: { crumb: 'Sales order' },
      },
      { path: 'inventory', element: <InventoryBalancesPage />, handle: { crumb: 'Inventory' } },
      {
        path: 'inventory/movements',
        element: <InventoryMovementsPage />,
        handle: { crumb: 'Movements' },
      },
      {
        path: 'inventory/adjust',
        element: <InventoryAdjustPage />,
        handle: { crumb: 'New adjustment' },
      },
      {
        path: 'inventory/transfer',
        element: <InventoryTransferPage />,
        handle: { crumb: 'New transfer' },
      },
      { path: 'imports', element: <ImportsPage />, handle: { crumb: 'Import products' } },
      { path: 'team', element: <TeamPage />, handle: { crumb: 'Team' } },
      { path: 'settings', element: <SettingsPage />, handle: { crumb: 'Settings' } },
      { path: 'audit', element: <AuditPage />, handle: { crumb: 'Audit log' } },
      { path: 'admin', element: <AdminPage />, handle: { crumb: 'Platform admin' } },
    ],
  },
  { path: '*', element: <NotFoundPage /> },
])

export default function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </AuthProvider>
  )
}
