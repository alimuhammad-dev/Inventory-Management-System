import { useQuery } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { ArrowLeftRight, History, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { PaginationFooter } from '@/components/pagination-footer'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useShell } from '@/layouts/app-shell'
import { listProducts, listWarehouses } from '@/lib/catalog-api'
import { listLevels } from '@/lib/inventory-api'
import { formatQuantity, isLowStock } from '@/lib/inventory-utils'
import { canWriteStock } from '@/lib/permissions'
import type { InventoryLevel } from '@/types/api'

const PAGE_LIMIT = 20

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, InventoryLevel>()

/** Balances per (variant, warehouse) with filters, low-stock flag, unit-aware quantities. */
export function InventoryBalancesPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteStock(role)

  const [warehouseId, setWarehouseId] = useState('')
  const [productId, setProductId] = useState('')
  const [lowStock, setLowStock] = useState(false)
  const [page, setPage] = useState(0)

  const offset = page * PAGE_LIMIT
  const levelsQuery = useQuery({
    queryKey: ['org', organizationId, 'levels', { warehouseId, productId, lowStock, offset }],
    queryFn: () =>
      listLevels({
        warehouseId: warehouseId || undefined,
        productId: productId || undefined,
        lowStock: lowStock || undefined,
        limit: PAGE_LIMIT,
        offset,
      }),
  })
  const warehousesQuery = useQuery({
    queryKey: ['org', organizationId, 'warehouses', 'active'],
    queryFn: () => listWarehouses({ status: 'active', limit: 100 }),
  })
  const productsQuery = useQuery({
    queryKey: ['org', organizationId, 'products', 'picker'],
    queryFn: () => listProducts({ limit: 100 }),
  })
  const warehouses = warehousesQuery.data?.items ?? []
  const products = productsQuery.data?.items ?? []

  const hasFilters = Boolean(warehouseId || productId || lowStock)

  const columns = columnHelper.columns([
    columnHelper.accessor('sku', { header: 'SKU' }),
    columnHelper.accessor('product_name', { header: 'Product' }),
    columnHelper.accessor('warehouse_code', { header: 'Warehouse' }),
    columnHelper.accessor('on_hand', {
      header: 'On hand',
      cell: (info) => `${formatQuantity(info.getValue())} ${info.row.original.unit_code}`,
    }),
    columnHelper.accessor('reorder_rule', {
      header: 'Reorder at',
      cell: (info) => {
        const rule = info.getValue()
        return rule ? formatQuantity(rule.threshold) : '—'
      },
    }),
    columnHelper.display({
      id: 'stock-status',
      header: 'Status',
      cell: (info) =>
        isLowStock(info.row.original) ? (
          <span className="inline-flex rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
            Low stock
          </span>
        ) : (
          <span className="text-muted-foreground text-xs">OK</span>
        ),
    }),
  ])

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">Inventory</h1>
        <div className="flex gap-2">
          <Button variant="outline" asChild>
            <Link to="/app/inventory/movements">
              <History className="size-4" aria-hidden="true" />
              Movement history
            </Link>
          </Button>
          {canWrite && (
            <>
              <Button variant="outline" asChild>
                <Link to="/app/inventory/transfer">
                  <ArrowLeftRight className="size-4" aria-hidden="true" />
                  New transfer
                </Link>
              </Button>
              <Button asChild>
                <Link to="/app/inventory/adjust">
                  <Plus className="size-4" aria-hidden="true" />
                  New adjustment
                </Link>
              </Button>
            </>
          )}
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Filter balances</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-[1fr_1fr_auto]">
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
            aria-label="Filter by product"
            value={productId}
            onChange={(event) => {
              setProductId(event.target.value)
              setPage(0)
            }}
          >
            <option value="">All products</option>
            {products.map((product) => (
              <option key={product.id} value={product.id}>
                {product.name}
              </option>
            ))}
          </Select>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={lowStock}
              onChange={(event) => {
                setLowStock(event.target.checked)
                setPage(0)
              }}
            />
            Low stock only
          </label>
        </CardContent>
      </Card>

      {levelsQuery.isPending && (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}

      {levelsQuery.isError && (
        <p className="text-destructive text-sm">Failed to load balances. Please try again.</p>
      )}

      {levelsQuery.data && (
        <>
          <DataTable
            columns={columns}
            data={levelsQuery.data.items}
            empty={
              hasFilters ? (
                <EmptyState title="No balances match your filters" guidance="Try a different warehouse or product." />
              ) : (
                <EmptyState
                  title="No stock yet"
                  guidance="Post an opening-balance adjustment to bring stock into your warehouses."
                  action={
                    canWrite ? (
                      <Button asChild variant="outline">
                        <Link to="/app/inventory/adjust">Post an adjustment</Link>
                      </Button>
                    ) : undefined
                  }
                />
              )
            }
          />
          <PaginationFooter
            page={page}
            limit={PAGE_LIMIT}
            total={levelsQuery.data.total}
            onPage={setPage}
          />
        </>
      )}
    </div>
  )
}