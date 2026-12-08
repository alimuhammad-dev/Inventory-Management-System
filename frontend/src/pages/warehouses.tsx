import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Archive, Pencil, Plus, Search } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import type { UseFormReturn } from 'react-hook-form'
import { z } from 'zod'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { FormError } from '@/components/form-error'
import { NoPermission } from '@/components/no-permission'
import { PaginationFooter } from '@/components/pagination-footer'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmDialog, FormDialog } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import { archiveWarehouse, createWarehouse, listWarehouses, updateWarehouse } from '@/lib/catalog-api'
import { formatDate } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { canWriteWarehouses } from '@/lib/permissions'
import type { Warehouse } from '@/types/api'

const PAGE_LIMIT = 20

// Mirrors the backend WarehouseCreateRequest limits (UX-level only — the
// server remains the single rule source).
const warehouseSchema = z.object({
  code: z.string().min(1, 'Code is required').max(32, 'Code must be at most 32 characters'),
  name: z.string().min(1, 'Name is required').max(200, 'Name must be at most 200 characters'),
  address: z.string().max(500, 'Address must be at most 500 characters'),
})

type WarehouseFormValues = z.infer<typeof warehouseSchema>

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, Warehouse>()

function WarehouseFields({ form, idPrefix }: { form: UseFormReturn<WarehouseFormValues>; idPrefix: string }) {
  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${idPrefix}-code`}>Code *</Label>
          <Input
            id={`${idPrefix}-code`}
            placeholder="e.g. MAIN"
            aria-invalid={form.formState.errors.code ? true : undefined}
            {...form.register('code')}
          />
          {form.formState.errors.code && (
            <p className="text-destructive text-sm">{form.formState.errors.code.message}</p>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${idPrefix}-name`}>Name *</Label>
          <Input
            id={`${idPrefix}-name`}
            placeholder="e.g. Main Street Warehouse"
            aria-invalid={form.formState.errors.name ? true : undefined}
            {...form.register('name')}
          />
          {form.formState.errors.name && (
            <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
          )}
        </div>
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`${idPrefix}-address`}>Address</Label>
        <Textarea id={`${idPrefix}-address`} rows={2} {...form.register('address')} />
      </div>
    </div>
  )
}

function WarehouseCreateForm() {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<WarehouseFormValues>({
    resolver: zodResolver(warehouseSchema),
    defaultValues: { code: '', name: '', address: '' },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await createWarehouse({ code: values.code, name: values.name, address: values.address || null })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'warehouses'] })
      toast.success('Warehouse created.')
      form.reset()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <WarehouseFields form={form} idPrefix="create-warehouse" />
      <FormError message={error} />
      <Button type="submit" className="self-start" disabled={form.formState.isSubmitting}>
        <Plus className="size-4" aria-hidden="true" />
        Create warehouse
      </Button>
    </form>
  )
}

function WarehouseEditDialog({ warehouse, onDone }: { warehouse: Warehouse; onDone: () => void }) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<WarehouseFormValues>({
    resolver: zodResolver(warehouseSchema),
    defaultValues: { code: warehouse.code, name: warehouse.name, address: warehouse.address ?? '' },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateWarehouse(warehouse.id, {
        code: values.code,
        name: values.name,
        address: values.address || null,
      })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'warehouses'] })
      toast.success('Warehouse updated.')
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <WarehouseFields form={form} idPrefix="edit-warehouse" />
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Save warehouse
        </Button>
      </div>
    </form>
  )
}

export function WarehousesPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteWarehouses(role)
  const toast = useToast()
  const queryClient = useQueryClient()

  const [q, setQ] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [page, setPage] = useState(0)
  const [editing, setEditing] = useState<Warehouse | null>(null)
  const [archiving, setArchiving] = useState<Warehouse | null>(null)
  const [archiveBusy, setArchiveBusy] = useState(false)

  const offset = page * PAGE_LIMIT
  const warehousesQuery = useQuery({
    queryKey: ['org', organizationId, 'warehouses', { q, statusFilter, offset }],
    queryFn: () => listWarehouses({ q, status: statusFilter, limit: PAGE_LIMIT, offset }),
  })

  const hasFilters = Boolean(q || statusFilter)

  const onArchive = async (): Promise<void> => {
    if (!archiving) {
      return
    }
    setArchiveBusy(true)
    try {
      await archiveWarehouse(archiving.id)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'warehouses'] })
      toast.success('Warehouse archived.')
      setArchiving(null)
    } catch (err) {
      toast.error(describeApiError(err))
    } finally {
      setArchiveBusy(false)
    }
  }

  const columns = columnHelper.columns([
    columnHelper.accessor('code', { header: 'Code' }),
    columnHelper.accessor('name', { header: 'Name' }),
    columnHelper.accessor('address', {
      header: 'Address',
      cell: (info) => info.getValue() ?? '—',
    }),
    columnHelper.accessor('status', {
      header: 'Status',
      cell: (info) => <StatusBadge status={info.getValue()} />,
    }),
    columnHelper.accessor('created_at', {
      header: 'Created',
      cell: (info) => formatDate(info.getValue()),
    }),
    ...(canWrite
      ? [
          columnHelper.display({
            id: 'actions',
            header: 'Actions',
            cell: (info) => {
              const warehouse = info.row.original
              return (
                <div className="flex gap-1">
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Edit warehouse ${warehouse.code}`}
                    onClick={() => setEditing(warehouse)}
                  >
                    <Pencil className="size-4" aria-hidden="true" />
                  </Button>
                  {warehouse.status === 'active' && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Archive warehouse ${warehouse.code}`}
                      onClick={() => setArchiving(warehouse)}
                    >
                      <Archive className="size-4" aria-hidden="true" />
                    </Button>
                  )}
                </div>
              )
            },
          }),
        ]
      : []),
  ])

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Warehouses</h1>
      {!canWrite && <NoPermission action="create or edit warehouses" />}

      {canWrite && (
        <Card>
          <CardHeader>
            <CardTitle>New warehouse</CardTitle>
            <CardDescription>
              Warehouses are the physical locations where stock is held. Inventory moves into them in a later phase.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <WarehouseCreateForm />
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Filter warehouses</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-[1fr_auto_auto]">
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              setQ(searchInput.trim())
              setPage(0)
            }}
          >
            <Input
              aria-label="Search warehouses"
              placeholder="Search by code or name…"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
            />
            <Button type="submit" variant="outline" size="icon" aria-label="Search">
              <Search className="size-4" aria-hidden="true" />
            </Button>
          </form>
          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value)
              setPage(0)
            }}
          >
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="archived">Archived</option>
          </Select>
        </CardContent>
      </Card>

      {warehousesQuery.isPending && (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}

      {warehousesQuery.isError && (
        <p className="text-destructive text-sm">Failed to load warehouses. Please try again.</p>
      )}

      {warehousesQuery.data && (
        <>
          <DataTable
            columns={columns}
            data={warehousesQuery.data.items}
            empty={
              hasFilters ? (
                <EmptyState
                  title="No warehouses match your filters"
                  guidance="Try a different search term or status."
                />
              ) : (
                <EmptyState
                  title="No warehouses yet"
                  guidance="Warehouses are the physical locations where you hold stock. Create your first warehouse to prepare for receiving inventory."
                />
              )
            }
          />
          <PaginationFooter
            page={page}
            limit={PAGE_LIMIT}
            total={warehousesQuery.data.total}
            onPage={setPage}
          />
        </>
      )}

      <FormDialog
        open={editing !== null}
        title="Edit warehouse"
        onOpenChange={(open) => {
          if (!open) {
            setEditing(null)
          }
        }}
      >
        {editing && <WarehouseEditDialog key={editing.id} warehouse={editing} onDone={() => setEditing(null)} />}
      </FormDialog>

      <ConfirmDialog
        open={archiving !== null}
        title={archiving ? `Archive warehouse ${archiving.code}?` : 'Archive warehouse?'}
        description="The warehouse is soft-archived — history keeps it, but it can no longer be used for new operations."
        confirmLabel="Archive warehouse"
        destructive
        busy={archiveBusy}
        onConfirm={() => void onArchive()}
        onOpenChange={(open) => {
          if (!open) {
            setArchiving(null)
          }
        }}
      />
    </div>
  )
}