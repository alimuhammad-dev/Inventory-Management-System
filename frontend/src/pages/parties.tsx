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
import { archiveParty, createParty, listParties, updateParty } from '@/lib/catalog-api'
import { formatDate } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { canWriteCustomers, canWriteSuppliers } from '@/lib/permissions'
import type { Party } from '@/types/api'

const PAGE_LIMIT = 20

type PartyKind = 'suppliers' | 'customers'

// Mirrors the backend PartyCreateRequest limits (UX-level only — the server
// remains the single rule source).
const partySchema = z.object({
  name: z.string().min(1, 'Name is required').max(200, 'Name must be at most 200 characters'),
  email: z.string().max(320, 'Email must be at most 320 characters'),
  phone: z.string().max(50, 'Phone must be at most 50 characters'),
  address: z.string().max(500, 'Address must be at most 500 characters'),
})

type PartyFormValues = z.infer<typeof partySchema>

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, Party>()

function PartyFields({ form, idPrefix }: { form: UseFormReturn<PartyFormValues>; idPrefix: string }) {
  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${idPrefix}-name`}>Name *</Label>
          <Input
            id={`${idPrefix}-name`}
            aria-invalid={form.formState.errors.name ? true : undefined}
            {...form.register('name')}
          />
          {form.formState.errors.name && (
            <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${idPrefix}-email`}>Email</Label>
          <Input id={`${idPrefix}-email`} type="email" {...form.register('email')} />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${idPrefix}-phone`}>Phone</Label>
          <Input id={`${idPrefix}-phone`} type="tel" {...form.register('phone')} />
        </div>
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`${idPrefix}-address`}>Address</Label>
        <Textarea id={`${idPrefix}-address`} rows={2} {...form.register('address')} />
      </div>
    </div>
  )
}

function PartyCreateForm({ kind, entityName }: { kind: PartyKind; entityName: string }) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<PartyFormValues>({
    resolver: zodResolver(partySchema),
    defaultValues: { name: '', email: '', phone: '', address: '' },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await createParty(kind, {
        name: values.name,
        email: values.email || null,
        phone: values.phone || null,
        address: values.address || null,
      })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, kind] })
      toast.success(`${entityName} created.`)
      form.reset()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <PartyFields form={form} idPrefix={`create-${kind}`} />
      <FormError message={error} />
      <Button type="submit" className="self-start" disabled={form.formState.isSubmitting}>
        <Plus className="size-4" aria-hidden="true" />
        Create {entityName.toLowerCase()}
      </Button>
    </form>
  )
}

function PartyEditDialog({
  kind,
  party,
  entityName,
  onDone,
}: {
  kind: PartyKind
  party: Party
  entityName: string
  onDone: () => void
}) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<PartyFormValues>({
    resolver: zodResolver(partySchema),
    defaultValues: {
      name: party.name,
      email: party.email ?? '',
      phone: party.phone ?? '',
      address: party.address ?? '',
    },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateParty(kind, party.id, {
        name: values.name,
        email: values.email || null,
        phone: values.phone || null,
        address: values.address || null,
      })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, kind] })
      toast.success(`${entityName} updated.`)
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <PartyFields form={form} idPrefix={`edit-${kind}`} />
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Save {entityName.toLowerCase()}
        </Button>
      </div>
    </form>
  )
}

/** Shared suppliers/customers page — the two resources differ only in wording. */
export function PartiesPage({ kind }: { kind: PartyKind }) {
  const { organizationId, role } = useShell()
  const canWrite = kind === 'suppliers' ? canWriteSuppliers(role) : canWriteCustomers(role)
  const toast = useToast()
  const queryClient = useQueryClient()

  const [q, setQ] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [page, setPage] = useState(0)
  const [editing, setEditing] = useState<Party | null>(null)
  const [archiving, setArchiving] = useState<Party | null>(null)
  const [archiveBusy, setArchiveBusy] = useState(false)

  const title = kind === 'suppliers' ? 'Suppliers' : 'Customers'
  const entityName = kind === 'suppliers' ? 'Supplier' : 'Customer'
  const description =
    kind === 'suppliers'
      ? 'Suppliers are the vendors you purchase stock from.'
      : 'Customers are the businesses you sell to.'
  const emptyGuidance =
    kind === 'suppliers'
      ? 'Suppliers are the vendors you purchase stock from. Create your first supplier to prepare for purchase orders.'
      : 'Customers are the businesses you sell to. Create your first customer to prepare for sales orders.'

  const offset = page * PAGE_LIMIT
  const partiesQuery = useQuery({
    queryKey: ['org', organizationId, kind, { q, statusFilter, offset }],
    queryFn: () => listParties(kind, { q, status: statusFilter, limit: PAGE_LIMIT, offset }),
  })

  const hasFilters = Boolean(q || statusFilter)

  const onArchive = async (): Promise<void> => {
    if (!archiving) {
      return
    }
    setArchiveBusy(true)
    try {
      await archiveParty(kind, archiving.id)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, kind] })
      toast.success(`${entityName} archived.`)
      setArchiving(null)
    } catch (err) {
      toast.error(describeApiError(err))
    } finally {
      setArchiveBusy(false)
    }
  }

  const columns = columnHelper.columns([
    columnHelper.accessor('name', { header: 'Name' }),
    columnHelper.accessor('email', {
      header: 'Email',
      cell: (info) => info.getValue() ?? '—',
    }),
    columnHelper.accessor('phone', {
      header: 'Phone',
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
              const party = info.row.original
              return (
                <div className="flex gap-1">
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Edit ${kind === 'suppliers' ? 'supplier' : 'customer'} ${party.name}`}
                    onClick={() => setEditing(party)}
                  >
                    <Pencil className="size-4" aria-hidden="true" />
                  </Button>
                  {party.status === 'active' && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Archive ${kind === 'suppliers' ? 'supplier' : 'customer'} ${party.name}`}
                      onClick={() => setArchiving(party)}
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
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      {!canWrite && <NoPermission action={`create or edit ${kind}`} />}

      {canWrite && (
        <Card>
          <CardHeader>
            <CardTitle>New {entityName.toLowerCase()}</CardTitle>
            <CardDescription>{description}</CardDescription>
          </CardHeader>
          <CardContent>
            <PartyCreateForm kind={kind} entityName={entityName} />
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Filter {title.toLowerCase()}</CardTitle>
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
              aria-label={`Search ${title.toLowerCase()}`}
              placeholder="Search by name or email…"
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

      {partiesQuery.isPending && (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}

      {partiesQuery.isError && (
        <p className="text-destructive text-sm">Failed to load {title.toLowerCase()}. Please try again.</p>
      )}

      {partiesQuery.data && (
        <>
          <DataTable
            columns={columns}
            data={partiesQuery.data.items}
            empty={
              hasFilters ? (
                <EmptyState title={`No ${title.toLowerCase()} match your filters`} guidance="Try a different search term or status." />
              ) : (
                <EmptyState title={`No ${title.toLowerCase()} yet`} guidance={emptyGuidance} />
              )
            }
          />
          <PaginationFooter
            page={page}
            limit={PAGE_LIMIT}
            total={partiesQuery.data.total}
            onPage={setPage}
          />
        </>
      )}

      <FormDialog
        open={editing !== null}
        title={`Edit ${entityName.toLowerCase()}`}
        onOpenChange={(open) => {
          if (!open) {
            setEditing(null)
          }
        }}
      >
        {editing && (
          <PartyEditDialog key={editing.id} kind={kind} party={editing} entityName={entityName} onDone={() => setEditing(null)} />
        )}
      </FormDialog>

      <ConfirmDialog
        open={archiving !== null}
        title={archiving ? `Archive ${entityName.toLowerCase()} ${archiving.name}?` : `Archive ${entityName.toLowerCase()}?`}
        description="The record is soft-archived — history keeps it, but it can no longer be used for new operations."
        confirmLabel={`Archive ${entityName.toLowerCase()}`}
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