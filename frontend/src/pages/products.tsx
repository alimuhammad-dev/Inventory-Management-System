import { useQuery } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Plus, Search } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { NoPermission } from '@/components/no-permission'
import { PaginationFooter } from '@/components/pagination-footer'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useShell } from '@/layouts/app-shell'
import { categoryTree, listProducts } from '@/lib/catalog-api'
import { flattenTree, formatDate } from '@/lib/catalog-utils'
import { canWriteCatalog } from '@/lib/permissions'
import type { Product } from '@/types/api'

const PAGE_LIMIT = 20

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, Product>()
const columns = columnHelper.columns([
  columnHelper.accessor('name', {
    header: 'Name',
    cell: (info) => (
      <Link
        to={`/app/products/${info.row.original.id}`}
        className="text-primary underline-offset-4 hover:underline"
      >
        {info.getValue()}
      </Link>
    ),
  }),
  columnHelper.accessor('status', {
    header: 'Status',
    cell: (info) => <StatusBadge status={info.getValue()} />,
  }),
  columnHelper.accessor('created_at', {
    header: 'Created',
    cell: (info) => formatDate(info.getValue()),
  }),
])

export function ProductsPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteCatalog(role)
  const [searchParams, setSearchParams] = useSearchParams()

  const q = searchParams.get('q') ?? ''
  const categoryFilter = searchParams.get('category') ?? ''
  const statusFilter = searchParams.get('status') ?? ''
  const page = Math.max(0, Number.parseInt(searchParams.get('page') ?? '0', 10) || 0)
  const offset = page * PAGE_LIMIT

  const setParam = (key: string, value: string): void => {
    setSearchParams(
      (previous) => {
        const next = new URLSearchParams(previous)
        if (value) {
          next.set(key, value)
        } else {
          next.delete(key)
        }
        if (key !== 'page') {
          next.delete('page')
        }
        return next
      },
      { replace: true },
    )
  }

  const [searchInput, setSearchInput] = useState(q)

  const productsQuery = useQuery({
    queryKey: ['org', organizationId, 'products', { q, categoryFilter, statusFilter, offset }],
    queryFn: () =>
      listProducts({
        q,
        category_id: categoryFilter,
        status: statusFilter,
        limit: PAGE_LIMIT,
        offset,
      }),
  })
  const treeQuery = useQuery({
    queryKey: ['org', organizationId, 'categories-tree'],
    queryFn: () => categoryTree(),
  })

  const flatCategories = flattenTree(treeQuery.data ?? [])
  const hasFilters = Boolean(q || categoryFilter || statusFilter)

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">Products</h1>
        {canWrite ? (
          <Button asChild>
            <Link to="/app/products/new">
              <Plus className="size-4" aria-hidden="true" />
              New product
            </Link>
          </Button>
        ) : null}
      </div>
      {!canWrite && <NoPermission action="create or edit products" />}

      <Card>
        <CardHeader>
          <CardTitle>Filter products</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-[1fr_auto_auto_auto]">
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              setParam('q', searchInput.trim())
            }}
          >
            <Input
              aria-label="Search products"
              placeholder="Search by name or SKU…"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
            />
            <Button type="submit" variant="outline" size="icon" aria-label="Search">
              <Search className="size-4" aria-hidden="true" />
            </Button>
          </form>
          <Select
            aria-label="Filter by category"
            value={categoryFilter}
            onChange={(event) => setParam('category', event.target.value)}
          >
            <option value="">All categories</option>
            {flatCategories.map(({ node, depth }) => (
              <option key={node.id} value={node.id}>
                {'— '.repeat(depth)}
                {node.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(event) => setParam('status', event.target.value)}
          >
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="archived">Archived</option>
          </Select>
        </CardContent>
      </Card>

      {productsQuery.isPending && (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}

      {productsQuery.isError && (
        <p className="text-destructive text-sm">Failed to load products. Please try again.</p>
      )}

      {productsQuery.data && (
        <>
          <DataTable
            columns={columns}
            data={productsQuery.data.items}
            empty={
              hasFilters ? (
                <EmptyState
                  title="No products match your filters"
                  guidance="Try a different search term, category, or status."
                />
              ) : (
                <EmptyState
                  title="No products yet"
                  guidance="Products are the items you stock and sell. Create your first product to start building your catalog."
                  action={
                    canWrite ? (
                      <Button asChild variant="outline">
                        <Link to="/app/products/new">Create a product</Link>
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
            total={productsQuery.data.total}
            onPage={(next) => setParam('page', String(next))}
          />
        </>
      )}
    </div>
  )
}