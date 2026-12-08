import { useQuery } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { useState } from 'react'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { PaginationFooter } from '@/components/pagination-footer'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useShell } from '@/layouts/app-shell'
import { listWarehouses } from '@/lib/catalog-api'
import { listMovements } from '@/lib/inventory-api'
import { formatDateTime, formatQuantity } from '@/lib/inventory-utils'
import type { MovementType, StockMovement } from '@/types/api'

const PAGE_LIMIT = 20

const MOVEMENT_TYPES: { value: MovementType; label: string }[] = [
  { value: 'adjustment', label: 'Adjustment' },
  { value: 'transfer_out', label: 'Transfer out' },
  { value: 'transfer_in', label: 'Transfer in' },
  { value: 'receipt', label: 'Receipt' },
  { value: 'fulfillment', label: 'Fulfillment' },
]

const TYPE_STYLES: Record<string, string> = {
  receipt: 'bg-emerald-100 text-emerald-800',
  transfer_in: 'bg-emerald-100 text-emerald-800',
  fulfillment: 'bg-rose-100 text-rose-800',
  transfer_out: 'bg-rose-100 text-rose-800',
  adjustment: 'bg-muted text-muted-foreground',
}

/** Shared pill chrome for the type badge (kept short to satisfy the 120-col check). */
const BADGE_BASE = 'inline-flex rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap'

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, StockMovement>()

/** Append-only movement history: recorded exactly as it happened, newest last. */
export function InventoryMovementsPage() {
  const { organizationId } = useShell()

  const [warehouseId, setWarehouseId] = useState('')
  const [movementType, setMovementType] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(0)

  const offset = page * PAGE_LIMIT
  const movementsQuery = useQuery({
    queryKey: ['org', organizationId, 'movements', { warehouseId, movementType, from, to, offset }],
    queryFn: () =>
      listMovements({
        warehouseId: warehouseId || undefined,
        type: movementType || undefined,
        from: from || undefined,
        // A date-only "to" would cut the day off at midnight — extend to end of day.
        to: to ? `${to}T23:59:59.999999` : undefined,
        limit: PAGE_LIMIT,
        offset,
      }),
  })
  const warehousesQuery = useQuery({
    queryKey: ['org', organizationId, 'warehouses', 'active'],
    queryFn: () => listWarehouses({ status: 'active', limit: 100 }),
  })
  const warehouses = warehousesQuery.data?.items ?? []

  const hasFilters = Boolean(warehouseId || movementType || from || to)

  const columns = columnHelper.columns([
    columnHelper.accessor('occurred_at', {
      header: 'When',
      cell: (info) => formatDateTime(info.getValue()),
    }),
    columnHelper.accessor('sku', { header: 'SKU' }),
    columnHelper.accessor('warehouse_code', { header: 'Warehouse' }),
    columnHelper.accessor('type', {
      header: 'Type',
      cell: (info) => (
        <span
          className={`${BADGE_BASE} ${TYPE_STYLES[info.getValue()] ?? 'bg-muted text-muted-foreground'}`}
        >
          {info.getValue()}
        </span>
      ),
    }),
    columnHelper.accessor('quantity', {
      header: 'Quantity',
      cell: (info) => {
        const value = info.getValue()
        return (
          <span className={value.startsWith('-') ? 'text-rose-600' : 'text-emerald-600'}>
            {formatQuantity(value)}
          </span>
        )
      },
    }),
    columnHelper.accessor('reference_type', {
      header: 'Reference',
      cell: (info) => info.getValue() ?? '—',
    }),
  ])

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Movement history</h1>
      <p className="text-muted-foreground text-sm">
        Movements are immutable — they are recorded exactly as they happened and can never be edited
        or deleted.
      </p>

      <Card>
        <CardHeader>
          <CardTitle>Filter movements</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Select
            aria-label="Filter by warehouse"
            value={warehouseId}
            onChange={(event) => {
              setWarehouseId(event.target.value)
              setPage(0)
            }}
          >
            <option value="">All warehouses</option>
            {warehouses.map((warehouse) => (
              <option key={warehouse.id} value={warehouse.id}>
                {warehouse.code} — {warehouse.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by type"
            value={movementType}
            onChange={(event) => {
              setMovementType(event.target.value)
              setPage(0)
            }}
          >
            <option value="">All types</option>
            {MOVEMENT_TYPES.map((type) => (
              <option key={type.value} value={type.value}>
                {type.label}
              </option>
            ))}
          </Select>
          <Input
            type="date"
            aria-label="From date"
            value={from}
            onChange={(event) => {
              setFrom(event.target.value)
              setPage(0)
            }}
          />
          <Input
            type="date"
            aria-label="To date"
            value={to}
            onChange={(event) => {
              setTo(event.target.value)
              setPage(0)
            }}
          />
        </CardContent>
      </Card>

      {movementsQuery.isPending && (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}

      {movementsQuery.isError && (
        <p className="text-destructive text-sm">Failed to load movements. Please try again.</p>
      )}

      {movementsQuery.data && (
        <>
          <DataTable
            columns={columns}
            data={movementsQuery.data.items}
            empty={
              hasFilters ? (
                <EmptyState
                  title="No movements match your filters"
                  guidance="Try a wider time window or different filters."
                />
              ) : (
                <EmptyState
                  title="No movements yet"
                  guidance={
                    'Every stock operation appends movements here — post an adjustment or transfer to see history.'
                  }
                />
              )
            }
          />
          <PaginationFooter
            page={page}
            limit={PAGE_LIMIT}
            total={movementsQuery.data.total}
            onPage={setPage}
          />
        </>
      )}
    </div>
  )
}