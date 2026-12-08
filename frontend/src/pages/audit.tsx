import { useQuery } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Search } from 'lucide-react'
import { useState } from 'react'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { NoPermission } from '@/components/no-permission'
import { PaginationFooter } from '@/components/pagination-footer'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { useShell } from '@/layouts/app-shell'
import { canReadAudit } from '@/lib/permissions'
import { listAuditLogs } from '@/lib/team-api'
import type { AuditLogEntry } from '@/types/api'

const PAGE_LIMIT = 20

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, AuditLogEntry>()

interface AuditFilters {
  action: string
  entityType: string
  from: string
  to: string
}

const EMPTY_FILTERS: AuditFilters = { action: '', entityType: '', from: '', to: '' }

/**
 * Audit log page (design route /app/audit) — audit.read (owner,
 * inventory_manager). The trail is append-only; metadata is sanitized
 * server-side (allowlisted keys per action) and rendered read-only here.
 */
export function AuditPage() {
  const { organizationId, role } = useShell()
  const canRead = canReadAudit(role)

  const [filters, setFilters] = useState<AuditFilters>(EMPTY_FILTERS)
  const [draft, setDraft] = useState<AuditFilters>(EMPTY_FILTERS)
  const [page, setPage] = useState(0)

  const offset = page * PAGE_LIMIT
  const entriesQuery = useQuery({
    queryKey: ['org', organizationId, 'audit', { filters, offset }],
    queryFn: () =>
      listAuditLogs({
        action: filters.action,
        entityType: filters.entityType,
        from: filters.from,
        to: filters.to,
        limit: PAGE_LIMIT,
        offset,
      }),
    enabled: canRead,
  })

  const hasFilters = Boolean(filters.action || filters.entityType || filters.from || filters.to)

  const columns = columnHelper.columns([
    columnHelper.accessor('occurred_at', {
      header: 'Occurred',
      cell: (info) => new Date(info.getValue()).toLocaleString(),
    }),
    columnHelper.display({
      id: 'actor',
      header: 'Actor',
      cell: (info) => {
        const entry = info.row.original
        // Platform actions are performed by a non-member platform admin.
        if (entry.metadata.platform === true) {
          return 'Platform admin'
        }
        return entry.actor_email ?? '—'
      },
    }),
    columnHelper.accessor('action', { header: 'Action' }),
    columnHelper.accessor('entity_type', { header: 'Entity type' }),
    columnHelper.display({
      id: 'entity_id',
      header: 'Entity',
      cell: (info) => {
        const entityId = info.row.original.entity_id
        if (!entityId) {
          return '—'
        }
        return (
          <span title={entityId} className="font-mono text-xs">
            {entityId.slice(0, 8)}…
          </span>
        )
      },
    }),
    columnHelper.accessor('metadata', {
      header: 'Metadata',
      cell: (info) => {
        const raw = JSON.stringify(info.getValue())
        return (
          <code title={raw} className="text-xs">
            {raw.length > 48 ? `${raw.slice(0, 48)}…` : raw}
          </code>
        )
      },
    }),
  ])

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Audit log</h1>
      {!canRead && <NoPermission action="view the audit log" />}

      {canRead && (
        <Card>
          <CardHeader>
            <CardTitle>Activity trail</CardTitle>
            <CardDescription>
              Append-only record of changes in this organization. Platform actions carry a platform marker.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <form
              className="grid gap-3 sm:grid-cols-[1fr_1fr_auto_auto_auto]"
              onSubmit={(event) => {
                event.preventDefault()
                setFilters({ ...draft })
                setPage(0)
              }}
            >
              <div className="flex flex-col gap-2">
                <Label htmlFor="audit-action">Action</Label>
                <Input
                  id="audit-action"
                  placeholder="e.g. product.created"
                  value={draft.action}
                  onChange={(event) => setDraft({ ...draft, action: event.target.value })}
                />
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="audit-entity-type">Entity type</Label>
                <Input
                  id="audit-entity-type"
                  placeholder="e.g. product"
                  value={draft.entityType}
                  onChange={(event) => setDraft({ ...draft, entityType: event.target.value })}
                />
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="audit-from">From</Label>
                <Input
                  id="audit-from"
                  type="date"
                  value={draft.from}
                  onChange={(event) => setDraft({ ...draft, from: event.target.value })}
                />
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="audit-to">To</Label>
                <Input
                  id="audit-to"
                  type="date"
                  value={draft.to}
                  onChange={(event) => setDraft({ ...draft, to: event.target.value })}
                />
              </div>
              <div className="flex items-end">
                <Button type="submit" variant="outline">
                  <Search className="size-4" aria-hidden="true" />
                  Apply
                </Button>
              </div>
            </form>

            {entriesQuery.isPending && (
              <div className="flex flex-col gap-2">
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
              </div>
            )}
            {entriesQuery.isError && (
              <p className="text-destructive text-sm">Failed to load the audit log. Please try again.</p>
            )}
            {entriesQuery.data && (
              <>
                <DataTable
                  columns={columns}
                  data={entriesQuery.data.items}
                  empty={
                    hasFilters ? (
                      <EmptyState
                        title="No entries match your filters"
                        guidance="Try a different action, entity type, or date range."
                      />
                    ) : (
                      <EmptyState
                        title="No audit entries yet"
                        guidance="Changes in this organization appear here as they happen."
                      />
                    )
                  }
                />
                <PaginationFooter
                  page={page}
                  limit={PAGE_LIMIT}
                  total={entriesQuery.data.total}
                  onPage={setPage}
                />
              </>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  )
}