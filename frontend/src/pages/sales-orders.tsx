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
import { listSalesOrders } from '@/lib/orders-api'
import { canWriteSalesOrders } from '@/lib/permissions'
import type { SalesOrderSummary } from '@/types/api'

const PAGE_LIMIT = 20

const SO_STATUSES = ['draft', 'confirmed', 'partially_fulfilled', 'fulfilled', 'cancelled']

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, SalesOrderSummary>()

/** Sales orders list (design route /app/sales-orders). */
export function SalesOrdersPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteSalesOrders(role)

  const [statusFilter, setStatusFilter] = useState('')
  const [customerFilter, setCustomerFilter] = useState('')
  const [page, setPage] = useState(0)

  const offset = page * PAGE_LIMIT
  const ordersQuery = useQuery({
    queryKey: ['org', organizationId, 'sales-orders', { statusFilter, customerFilter, offset }],
    queryFn: () =>
      listSalesOrders({
        status: statusFilter,
        customerId: customerFilter,
        limit: PAGE_LIMIT,
        offset,
      }),
  })
  const customersQuery = useQuery({
    queryKey: ['org', organizationId, 'customers', 'picker'],
    queryFn: () => listParties('customers', { status: 'active', limit: 100 }),
  })
  const customers = customersQuery.data?.items ?? []

  const hasFilters = Boolean(statusFilter || customerFilter)

  const columns = columnHelper.columns([
    columnHelper.accessor('customer_name', {
      header: 'Customer',
      cell: (info) => (
        <Link
          to={`/app/sales-orders/${info.row.original.id}`}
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
        <h1 className="text-2xl font-semibold tracking-tight">Sales orders</h1>
        {canWrite && (
          <Button asChild>
            <Link to="/app/sales-orders/new">
              <Plus className="size-4" aria-hidden="true" />
              New sales order
            </Link>
          </Button>
        )}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Filter sales orders</CardTitle>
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
            {SO_STATUSES.map((status) => (
              <option key={status} value={status}>
                {status}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by customer"
            value={customerFilter}
            onChange={(event) => {
              setCustomerFilter(event.target.value)
              setPage(0)
            }}
          >
            <option value="">All customers</option>
            {customers.map((customer) => (
              <option key={customer.id} value={customer.id}>
                {customer.name}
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
        <p className="text-destructive text-sm">Failed to load sales orders. Please try again.</p>
      )}

      {ordersQuery.data && (
        <>
          <DataTable
            columns={columns}
            data={ordersQuery.data.items}
            empty={
              hasFilters ? (
                <EmptyState
                  title="No sales orders match your filters"
                  guidance="Try a different status or customer."
                />
              ) : (
                <EmptyState
                  title="No sales orders yet"
                  guidance="Create a draft sales order for a customer, then confirm it to make it fulfillable."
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