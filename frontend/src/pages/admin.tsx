import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { ShieldCheck, ShieldOff } from 'lucide-react'
import { useState } from 'react'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { NoPermission } from '@/components/no-permission'
import { PaginationFooter } from '@/components/pagination-footer'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useToast } from '@/components/ui/toast'
import { useAuth } from '@/hooks/use-auth'
import { formatDate } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { listAdminOrganizations, reactivateOrganization, suspendOrganization } from '@/lib/admin-api'
import type { AdminOrganization } from '@/types/api'

const PAGE_LIMIT = 20

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, AdminOrganization>()

/**
 * Platform administration page (design route /app/admin) — gated by the
 * user-scoped is_platform_admin flag, never tenant roles (design §2.2.2.12).
 * The server enforces the flag on every request.
 */
export function AdminPage() {
  const { isPlatformAdmin } = useAuth()
  const toast = useToast()
  const queryClient = useQueryClient()

  const [statusFilter, setStatusFilter] = useState('')
  const [page, setPage] = useState(0)
  const [suspending, setSuspending] = useState<AdminOrganization | null>(null)
  const [suspendBusy, setSuspendBusy] = useState(false)
  const [reactivating, setReactivating] = useState<AdminOrganization | null>(null)
  const [reactivateBusy, setReactivateBusy] = useState(false)

  const offset = page * PAGE_LIMIT
  const organizationsQuery = useQuery({
    queryKey: ['admin', 'organizations', { statusFilter, offset }],
    queryFn: () => listAdminOrganizations({ status: statusFilter, limit: PAGE_LIMIT, offset }),
    enabled: isPlatformAdmin,
  })

  const onSuspend = async (): Promise<void> => {
    if (!suspending) {
      return
    }
    setSuspendBusy(true)
    try {
      await suspendOrganization(suspending.id)
      await queryClient.invalidateQueries({ queryKey: ['admin', 'organizations'] })
      toast.success(`${suspending.name} suspended.`)
      setSuspending(null)
    } catch (err) {
      toast.error(describeApiError(err))
    } finally {
      setSuspendBusy(false)
    }
  }

  const onReactivate = async (): Promise<void> => {
    if (!reactivating) {
      return
    }
    setReactivateBusy(true)
    try {
      await reactivateOrganization(reactivating.id)
      await queryClient.invalidateQueries({ queryKey: ['admin', 'organizations'] })
      toast.success(`${reactivating.name} reactivated.`)
      setReactivating(null)
    } catch (err) {
      toast.error(describeApiError(err))
    } finally {
      setReactivateBusy(false)
    }
  }

  const columns = columnHelper.columns([
    columnHelper.accessor('name', { header: 'Organization' }),
    columnHelper.accessor('slug', {
      header: 'Slug',
      cell: (info) => <span className="font-mono text-xs">{info.getValue()}</span>,
    }),
    columnHelper.accessor('status', {
      header: 'Status',
      cell: (info) => <StatusBadge status={info.getValue()} />,
    }),
    columnHelper.accessor('member_count', { header: 'Members' }),
    columnHelper.accessor('created_at', {
      header: 'Created',
      cell: (info) => formatDate(info.getValue()),
    }),
    columnHelper.display({
      id: 'actions',
      header: 'Actions',
      cell: (info) => {
        const organization = info.row.original
        return organization.status === 'active' ? (
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Suspend ${organization.name}`}
            onClick={() => setSuspending(organization)}
          >
            <ShieldOff className="size-4" aria-hidden="true" />
          </Button>
        ) : (
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Reactivate ${organization.name}`}
            onClick={() => setReactivating(organization)}
          >
            <ShieldCheck className="size-4" aria-hidden="true" />
          </Button>
        )
      },
    }),
  ])

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Platform admin</h1>
      {!isPlatformAdmin && <NoPermission action="access platform administration" />}

      {isPlatformAdmin && (
        <Card>
          <CardHeader>
            <CardTitle>Organizations</CardTitle>
            <CardDescription>
              Suspending an organization blocks all member access immediately; every row is preserved
              and access is restored on reactivation.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <Select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(event) => {
                setStatusFilter(event.target.value)
                setPage(0)
              }}
              className="w-44"
            >
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="suspended">Suspended</option>
            </Select>

            {organizationsQuery.isPending && (
              <div className="flex flex-col gap-2">
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
              </div>
            )}
            {organizationsQuery.isError && (
              <p className="text-destructive text-sm">
                Failed to load organizations. Please try again.
              </p>
            )}
            {organizationsQuery.data && (
              <>
                <DataTable
                  columns={columns}
                  data={organizationsQuery.data.items}
                  empty={
                    statusFilter ? (
                      <EmptyState
                        title="No organizations match your filters"
                        guidance="Try a different status."
                      />
                    ) : (
                      <EmptyState
                        title="No organizations yet"
                        guidance="Organizations appear here as vendors register."
                      />
                    )
                  }
                />
                <PaginationFooter
                  page={page}
                  limit={PAGE_LIMIT}
                  total={organizationsQuery.data.total}
                  onPage={setPage}
                />
              </>
            )}
          </CardContent>
        </Card>
      )}

      <ConfirmDialog
        open={suspending !== null}
        title={suspending ? `Suspend ${suspending.name}?` : 'Suspend organization?'}
        description="Members of this organization immediately lose access. All data is preserved; reactivation restores access per memberships."
        confirmLabel="Suspend organization"
        destructive
        busy={suspendBusy}
        onConfirm={() => void onSuspend()}
        onOpenChange={(open) => {
          if (!open) {
            setSuspending(null)
          }
        }}
      />

      <ConfirmDialog
        open={reactivating !== null}
        title={reactivating ? `Reactivate ${reactivating.name}?` : 'Reactivate organization?'}
        description="Members regain access according to their memberships."
        confirmLabel="Reactivate organization"
        busy={reactivateBusy}
        onConfirm={() => void onReactivate()}
        onOpenChange={(open) => {
          if (!open) {
            setReactivating(null)
          }
        }}
      />
    </div>
  )
}