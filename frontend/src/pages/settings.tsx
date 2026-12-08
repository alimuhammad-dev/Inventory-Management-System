import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'

import { FormError } from '@/components/form-error'
import { NoPermission } from '@/components/no-permission'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { useToast } from '@/components/ui/toast'
import { useAuth } from '@/hooks/use-auth'
import { useShell } from '@/layouts/app-shell'
import { formatDate } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { canWriteOrgProfile } from '@/lib/permissions'
import { getOrganization, updateOrganization } from '@/lib/team-api'
import type { Organization } from '@/types/api'

// Mirrors the backend UpdateOrganizationRequest limits (UX-level only — the
// server remains the single rule source, including IANA timezone validation).
const profileSchema = z.object({
  name: z.string().min(1, 'Name is required').max(200, 'Name must be at most 200 characters'),
  industry: z.string().max(100, 'Industry must be at most 100 characters'),
  currency: z.string().regex(/^[A-Za-z]{3}$/, 'Currency is a 3-letter code (e.g. USD)'),
  timezone: z.string().min(1, 'Timezone is required').max(64, 'Timezone must be at most 64 characters'),
})

type ProfileFormValues = z.infer<typeof profileSchema>

function ProfileForm({
  organization,
  onSaved,
}: {
  organization: Organization
  onSaved: () => Promise<unknown>
}) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<ProfileFormValues>({
    resolver: zodResolver(profileSchema),
    defaultValues: {
      name: organization.name,
      industry: organization.industry ?? '',
      currency: organization.currency,
      timezone: organization.timezone,
    },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateOrganization(organizationId, {
        name: values.name,
        industry: values.industry || null,
        currency: values.currency,
        timezone: values.timezone,
      })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'profile'] })
      await onSaved()
      toast.success('Organization profile updated.')
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor="profile-name">Name</Label>
          <Input
            id="profile-name"
            aria-invalid={form.formState.errors.name ? true : undefined}
            {...form.register('name')}
          />
          {form.formState.errors.name && (
            <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="profile-industry">Industry</Label>
          <Input id="profile-industry" {...form.register('industry')} />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="profile-currency">Currency</Label>
          <Input
            id="profile-currency"
            aria-invalid={form.formState.errors.currency ? true : undefined}
            {...form.register('currency')}
          />
          {form.formState.errors.currency && (
            <p className="text-destructive text-sm">{form.formState.errors.currency.message}</p>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="profile-timezone">Timezone</Label>
          <Input
            id="profile-timezone"
            aria-invalid={form.formState.errors.timezone ? true : undefined}
            {...form.register('timezone')}
          />
          {form.formState.errors.timezone && (
            <p className="text-destructive text-sm">{form.formState.errors.timezone.message}</p>
          )}
        </div>
      </div>
      <FormError message={error} />
      <Button type="submit" className="self-start" disabled={form.formState.isSubmitting}>
        Save changes
      </Button>
    </form>
  )
}

/** Organization settings page (design route /app/settings) — owner only (org.profile.write). */
export function SettingsPage() {
  const { organizationId, role } = useShell()
  const { reloadMemberships } = useAuth()
  const canWrite = canWriteOrgProfile(role)

  const profileQuery = useQuery({
    queryKey: ['org', organizationId, 'profile'],
    queryFn: () => getOrganization(organizationId),
  })

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
      {!canWrite && <NoPermission action="edit the organization profile" />}

      {canWrite && (
        <>
          {profileQuery.isPending && <Skeleton className="h-72 w-full max-w-2xl" />}
          {profileQuery.isError && (
            <p className="text-destructive text-sm">
              Failed to load the organization profile. Please try again.
            </p>
          )}
          {profileQuery.data && (
            <>
              <Card className="max-w-2xl">
                <CardHeader>
                  <CardTitle>Organization profile</CardTitle>
                  <CardDescription>Visible to your team; the slug is fixed after creation.</CardDescription>
                </CardHeader>
                <CardContent>
                  <ProfileForm
                    key={profileQuery.data.id}
                    organization={profileQuery.data}
                    onSaved={reloadMemberships}
                  />
                </CardContent>
              </Card>

              <Card className="max-w-2xl">
                <CardHeader>
                  <CardTitle>Details</CardTitle>
                </CardHeader>
                <CardContent className="grid gap-3 text-sm sm:grid-cols-2">
                  <div className="flex flex-col gap-1">
                    <span className="text-muted-foreground">Slug</span>
                    <span className="font-mono">{profileQuery.data.slug}</span>
                  </div>
                  <div className="flex flex-col gap-1">
                    <span className="text-muted-foreground">Status</span>
                    <span>
                      <StatusBadge status={profileQuery.data.status} />
                    </span>
                  </div>
                  <div className="flex flex-col gap-1">
                    <span className="text-muted-foreground">Created</span>
                    <span>{formatDate(profileQuery.data.created_at)}</span>
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </>
      )}
    </div>
  )
}