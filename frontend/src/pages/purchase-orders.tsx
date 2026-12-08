import { useQuery } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { PaginationFooter } from '@/components/pagination-footer'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useShell } from '@/layouts/app-shell'
import { listParties } from '@/lib/catalog-api'
import { formatDate } from '@/lib/catalog-utils'
import { listPurchaseOrders } from '@/lib/orders-api'
import { canWritePurchaseOrders } from '@/lib/permissions'
import type { PurchaseOrderSummary } from '@/types/api'

const PAGE_LIMIT = 20

const PO_STATUSES = ['draft', 'submitted', 'partially_received', 'received', 'cancelled']

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, PurchaseOrderSummary>()

/** Purchase orders list (design route /app/purchase-orders). */
export function PurchaseOrdersPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWritePurchaseOrders(role)

  const [statusFilter, setStatusFilter] = useState('')
  const [supplierFilter, setSupplierFilter] = useState('')
  const [page, setPage] = useState(0)

  const offset = page * PAGE_LIMIT
  const ordersQuery = useQuery({
    queryKey: ['org', organizationId, 'purchase-orders', { statusFilter, supplierFilter, offset }],
    queryFn: () =>
      listPurchaseOrders({
        status: statusFilter,
        supplierId: supplierFilter,
        limit: PAGE_LIMIT,
        offset,
      }),
  })
  const suppliersQuery = useQuery({
    queryKey: ['org', organizationId, 'suppliers', 'picker'],
    queryFn: () => listParties('suppliers', { status: 'active', limit: 100 }),
  })
  const suppliers = suppliersQuery.data?.items ?? []

  const hasFilters = Boolean(statusFilter || supplierFilter)

  const columns = columnHelper.columns([
    columnHelper.accessor('supplier_name', {
      header: 'Supplier',
      cell: (info) => (
        <Link
          to={`/app/purchase-orders/${info.row.original.id}`}
          className="text-primary underline-offset-4 hover:underline"
        >
          {info.getValue()}
        </Link>
      ),
    }),
    columnHelper.accessor('reference', {
      header: 'Reference',
      cell: (info) => info.getValue() ?? '—',
    }),
    columnHelper.accessor('line_count', { header: 'Lines' }),
    columnHelper.accessor('status', {
      header: 'Status',
      cell: (info) => <StatusBadge status={info.getValue()} />,
    }),
    columnHelper.accessor('created_at', {
      header: 'Created',
      cell: (info) => formatDate(info.getValue()),
    }),
  ])

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">Purchase orders</h1>
        {canWrite && (
          <Button asChild>
            <Link to="/app/purchase-orders/new">
              <Plus className="size-4" aria-hidden="true" />
              New purchase order
            </Link>
          </Button>
        )}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Filter purchase orders</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2">
          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value)
              setPage(0)
            }}
          >
            <option value="">All statuses</option>
            {PO_STATUSES.map((status) => (
              <option key={status} value={status}>
                {status}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by supplier"
            value={supplierFilter}
            onChange={(event) => {
              setSupplierFilter(event.target.value)
              setPage(0)
            }}
          >
            <option value="">All suppliers</option>
            {suppliers.map((supplier) => (
              <option key={supplier.id} value={supplier.id}>
                {supplier.name}
              </option>
            ))}
          </Select>
        </CardContent>
      </Card>

      {ordersQuery.isPending && (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}

      {ordersQuery.isError && (
        <p className="text-destructive text-sm">Failed to load purchase orders. Please try again.</p>
      )}

      {ordersQuery.data && (
        <>
          <DataTable
            columns={columns}
            data={ordersQuery.data.items}
            empty={
              hasFilters ? (
                <EmptyState
                  title="No purchase orders match your filters"
                  guidance="Try a different status or supplier."
                />
              ) : (
                <EmptyState
                  title="No purchase orders yet"
                  guidance="Create a draft purchase order for a supplier, then submit it to make it receivable."
                />
              )
            }
          />
          <PaginationFooter
            page={page}
            limit={PAGE_LIMIT}
            total={ordersQuery.data.total}
            onPage={setPage}
          />
        </>
      )}
    </div>
  )
}