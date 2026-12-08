import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { UserMinus, UserPlus, X } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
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
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import { formatDate } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { canManageTeam } from '@/lib/permissions'
import {
  cancelInvitation,
  createInvitation,
  listInvitations,
  listMembers,
  removeMember,
  updateMemberRole,
} from '@/lib/team-api'
import type { Invitation, Member, Role } from '@/types/api'

const PAGE_LIMIT = 20

const ROLE_VALUES = [
  'owner',
  'inventory_manager',
  'warehouse_staff',
  'purchasing_staff',
  'sales_staff',
  'viewer',
] as const

const inviteSchema = z.object({
  email: z.string().email('Enter a valid email address'),
  role: z.enum(ROLE_VALUES),
})

type InviteFormValues = z.infer<typeof inviteSchema>

function invitationStatus(invitation: Invitation): string {
  if (invitation.used_at) {
    return 'used'
  }
  if (new Date(invitation.expires_at).getTime() < Date.now()) {
    return 'expired'
  }
  return 'pending'
}

const memberColumnHelper = createColumnHelper<typeof TABLE_FEATURES, Member>()
const invitationColumnHelper = createColumnHelper<typeof TABLE_FEATURES, Invitation>()

function InviteDialog({ organizationId, onDone }: { organizationId: string; onDone: () => void }) {
  const toast = useToast()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<InviteFormValues>({
    resolver: zodResolver(inviteSchema),
    defaultValues: { email: '', role: 'viewer' },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await createInvitation(organizationId, { email: values.email, role: values.role })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'invitations'] })
      toast.success('Invitation sent.')
      form.reset()
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="invite-email">Email</Label>
        <Input
          id="invite-email"
          type="email"
          aria-invalid={form.formState.errors.email ? true : undefined}
          {...form.register('email')}
        />
        {form.formState.errors.email && (
          <p className="text-destructive text-sm">{form.formState.errors.email.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="invite-role">Role</Label>
        <Select id="invite-role" {...form.register('role')}>
          {ROLE_VALUES.map((role) => (
            <option key={role} value={role}>
              {role}
            </option>
          ))}
        </Select>
      </div>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Send invitation
        </Button>
      </div>
    </form>
  )
}

/** Team management page (design route /app/team) — owner only (team.write). */
export function TeamPage() {
  const { organizationId, role } = useShell()
  const canManage = canManageTeam(role)
  const toast = useToast()
  const queryClient = useQueryClient()

  const [memberPage, setMemberPage] = useState(0)
  const [invitationPage, setInvitationPage] = useState(0)
  const [inviting, setInviting] = useState(false)
  const [removing, setRemoving] = useState<Member | null>(null)
  const [removeBusy, setRemoveBusy] = useState(false)
  const [cancelling, setCancelling] = useState<Invitation | null>(null)
  const [cancelBusy, setCancelBusy] = useState(false)

  const memberOffset = memberPage * PAGE_LIMIT
  const invitationOffset = invitationPage * PAGE_LIMIT
  const membersQuery = useQuery({
    queryKey: ['org', organizationId, 'members', { offset: memberOffset }],
    queryFn: () => listMembers(organizationId, { limit: PAGE_LIMIT, offset: memberOffset }),
  })
  const invitationsQuery = useQuery({
    queryKey: ['org', organizationId, 'invitations', { offset: invitationOffset }],
    queryFn: () => listInvitations(organizationId, { limit: PAGE_LIMIT, offset: invitationOffset }),
  })

  const onRoleChange = async (member: Member, nextRole: Role): Promise<void> => {
    try {
      await updateMemberRole(organizationId, member.user_id, nextRole)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'members'] })
      toast.success('Role updated.')
    } catch (err) {
      // Revert the select to the server's truth and surface the reason.
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'members'] })
      toast.error(describeApiError(err))
    }
  }

  const onRemove = async (): Promise<void> => {
    if (!removing) {
      return
    }
    setRemoveBusy(true)
    try {
      await removeMember(organizationId, removing.user_id)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'members'] })
      toast.success('Member removed.')
      setRemoving(null)
    } catch (err) {
      toast.error(describeApiError(err))
    } finally {
      setRemoveBusy(false)
    }
  }

  const onCancelInvitation = async (): Promise<void> => {
    if (!cancelling) {
      return
    }
    setCancelBusy(true)
    try {
      await cancelInvitation(organizationId, cancelling.id)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'invitations'] })
      toast.success('Invitation cancelled.')
      setCancelling(null)
    } catch (err) {
      toast.error(describeApiError(err))
    } finally {
      setCancelBusy(false)
    }
  }

  const memberColumns = memberColumnHelper.columns([
    memberColumnHelper.accessor('email', { header: 'Email' }),
    memberColumnHelper.accessor('role', {
      header: 'Role',
      cell: (info) => (
        <Select
          aria-label={`Change role for ${info.row.original.email}`}
          value={info.getValue()}
          onChange={(event) => void onRoleChange(info.row.original, event.target.value as Role)}
          className="h-8 w-44"
        >
          {ROLE_VALUES.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </Select>
      ),
    }),
    memberColumnHelper.accessor('status', {
      header: 'Status',
      cell: (info) => <StatusBadge status={info.getValue()} />,
    }),
    memberColumnHelper.accessor('created_at', {
      header: 'Joined',
      cell: (info) => formatDate(info.getValue()),
    }),
    memberColumnHelper.display({
      id: 'actions',
      header: 'Actions',
      cell: (info) => {
        const member = info.row.original
        if (member.status !== 'active') {
          return <span className="text-muted-foreground text-sm">—</span>
        }
        return (
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Remove ${member.email}`}
            onClick={() => setRemoving(member)}
          >
            <UserMinus className="size-4" aria-hidden="true" />
          </Button>
        )
      },
    }),
  ])

  const invitationColumns = invitationColumnHelper.columns([
    invitationColumnHelper.accessor('email', { header: 'Email' }),
    invitationColumnHelper.accessor('role', { header: 'Role' }),
    invitationColumnHelper.accessor('created_at', {
      header: 'Sent',
      cell: (info) => formatDate(info.getValue()),
    }),
    invitationColumnHelper.accessor('expires_at', {
      header: 'Expires',
      cell: (info) => formatDate(info.getValue()),
    }),
    invitationColumnHelper.display({
      id: 'status',
      header: 'Status',
      cell: (info) => <StatusBadge status={invitationStatus(info.row.original)} />,
    }),
    invitationColumnHelper.display({
      id: 'actions',
      header: 'Actions',
      cell: (info) => {
        const invitation = info.row.original
        if (invitationStatus(invitation) !== 'pending') {
          return <span className="text-muted-foreground text-sm">—</span>
        }
        return (
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Cancel invitation for ${invitation.email}`}
            onClick={() => setCancelling(invitation)}
          >
            <X className="size-4" aria-hidden="true" />
          </Button>
        )
      },
    }),
  ])

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Team</h1>
      {!canManage && <NoPermission action="manage the team" />}

      {canManage && (
        <>
          <div className="flex justify-end">
            <Button onClick={() => setInviting(true)}>
              <UserPlus className="size-4" aria-hidden="true" />
              Invite member
            </Button>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Members</CardTitle>
              <CardDescription>Role changes take effect on the member's next request.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {membersQuery.isPending && (
                <div className="flex flex-col gap-2">
                  <Skeleton className="h-9 w-full" />
                  <Skeleton className="h-9 w-full" />
                </div>
              )}
              {membersQuery.isError && (
                <p className="text-destructive text-sm">Failed to load members. Please try again.</p>
              )}
              {membersQuery.data && (
                <>
                  <DataTable
                    columns={memberColumns}
                    data={membersQuery.data.items}
                    empty={
                      <EmptyState
                        title="No members yet"
                        guidance="Invite people to collaborate in this organization."
                      />
                    }
                  />
                  <PaginationFooter
                    page={memberPage}
                    limit={PAGE_LIMIT}
                    total={membersQuery.data.total}
                    onPage={setMemberPage}
                  />
                </>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Invitations</CardTitle>
              <CardDescription>Pending invitations can be cancelled until accepted.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {invitationsQuery.isPending && (
                <div className="flex flex-col gap-2">
                  <Skeleton className="h-9 w-full" />
                  <Skeleton className="h-9 w-full" />
                </div>
              )}
              {invitationsQuery.isError && (
                <p className="text-destructive text-sm">
                  Failed to load invitations. Please try again.
                </p>
              )}
              {invitationsQuery.data && (
                <>
                  <DataTable
                    columns={invitationColumns}
                    data={invitationsQuery.data.items}
                    empty={
                      <EmptyState
                        title="No invitations yet"
                        guidance="Use “Invite member” to send your first invitation."
                      />
                    }
                  />
                  <PaginationFooter
                    page={invitationPage}
                    limit={PAGE_LIMIT}
                    total={invitationsQuery.data.total}
                    onPage={setInvitationPage}
                  />
                </>
              )}
            </CardContent>
          </Card>

          <FormDialog
            open={inviting}
            title="Invite member"
            description="The invitee signs in and accepts the invitation to join with the chosen role."
            onOpenChange={(open) => {
              if (!open) {
                setInviting(false)
              }
            }}
          >
            <InviteDialog organizationId={organizationId} onDone={() => setInviting(false)} />
          </FormDialog>

          <ConfirmDialog
            open={removing !== null}
            title={removing ? `Remove ${removing.email}?` : 'Remove member?'}
            description="The member loses access immediately. Their history is preserved."
            confirmLabel="Remove member"
            destructive
            busy={removeBusy}
            onConfirm={() => void onRemove()}
            onOpenChange={(open) => {
              if (!open) {
                setRemoving(null)
              }
            }}
          />

          <ConfirmDialog
            open={cancelling !== null}
            title={cancelling ? `Cancel invitation for ${cancelling.email}?` : 'Cancel invitation?'}
            description="The invitation token becomes invalid."
            confirmLabel="Cancel invitation"
            destructive
            busy={cancelBusy}
            onConfirm={() => void onCancelInvitation()}
            onOpenChange={(open) => {
              if (!open) {
                setCancelling(null)
              }
            }}
          />
        </>
      )}
    </div>
  )
}