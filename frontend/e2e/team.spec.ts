import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'

/**
 * Phase 6.6 team management E2E (tasks.md §6.6, spec §5.13), against the real API:
 *  1. Owner invites a member through the UI dialog; the dev-only token is
 *     captured from the UI's own create response (the same token the
 *     console-email link carries).
 *  2. The invitee registers and accepts → appears in the members table with
 *     the invited role; the invitation flips to used.
 *  3. An inline role change takes effect on the invitee's next request
 *     (GET /auth/me shows the new role).
 *  4. Removing the last active owner is blocked by the server (409) and the
 *     error is surfaced as an alert toast; the owner stays a member.
 *
 * Identity setup goes through the API; only the team page drives the UI.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

interface OrgSetup {
  email: string
  orgId: string
}

async function bootstrap(request: APIRequestContext, label: string): Promise<OrgSetup> {
  const email = uniqueEmail()
  const register = await request.post('/api/v1/auth/register', {
    data: { email, password: 'CorrectHorse9!' },
  })
  expect(register.ok()).toBeTruthy()
  const { access_token } = (await register.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }

  const orgResponse = await request.post('/api/v1/organizations', {
    headers,
    data: { name: `E2E ${label} Org ${Date.now()}`, currency: 'USD', timezone: 'UTC' },
  })
  expect(orgResponse.ok()).toBeTruthy()
  const organization = (await orgResponse.json()) as { id: string }

  return { email, orgId: organization.id }
}

async function signIn(page: Page, email: string): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)
}

test('team: invite, accept, role change on next request, last-owner removal blocked', async ({
  page,
  request,
}) => {
  const setup = await bootstrap(request, 'TEAM')
  const inviteeEmail = uniqueEmail()

  // --- Owner: invite a member through the UI dialog. ---
  await signIn(page, setup.email)
  await page.goto('/app/team')
  await expect(page.getByRole('heading', { name: 'Team' })).toBeVisible()

  await page.getByRole('button', { name: 'Invite member' }).click()
  await expect(page.getByRole('dialog', { name: 'Invite member' })).toBeVisible()
  await page.getByLabel('Email', { exact: true }).fill(inviteeEmail)
  await page.getByLabel('Role', { exact: true }).selectOption('inventory_manager')

  // The dev-only token rides on the UI's own create response (dev affordance).
  const invitationResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      response.url().includes(`/api/v1/organizations/${setup.orgId}/invitations`),
  )
  await page.getByRole('button', { name: 'Send invitation' }).click()
  const invitationResponse = await invitationResponsePromise
  expect(invitationResponse.ok()).toBeTruthy()
  const { token } = (await invitationResponse.json()) as { token: string }
  expect(token).toBeTruthy()

  await expect(page.getByRole('status').filter({ hasText: 'Invitation sent.' })).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // --- Invitee registers and accepts the single-use invitation. ---
  const inviteeRegister = await request.post('/api/v1/auth/register', {
    data: { email: inviteeEmail, password: 'CorrectHorse9!' },
  })
  expect(
    inviteeRegister.ok(),
    `invitee register failed: ${inviteeRegister.status()} ${await inviteeRegister.text()}`,
  ).toBeTruthy()
  const inviteeBody = (await inviteeRegister.json()) as { access_token?: string }
  const inviteeToken = inviteeBody.access_token ?? ''
  const accept = await request.post('/api/v1/invitations/accept', {
    headers: { Authorization: `Bearer ${inviteeToken}` },
    data: { token },
  })
  expect(accept.ok(), `accept failed: ${accept.status()} ${await accept.text()}`).toBeTruthy()

  // --- Member appears with the invited role; the invitation flips to used. ---
  await page.reload()
  const memberRoleSelect = page.getByRole('combobox', { name: `Change role for ${inviteeEmail}` })
  await expect(memberRoleSelect).toBeVisible()
  await expect(memberRoleSelect).toHaveValue('inventory_manager')
  await expect(
    page
      .getByRole('row')
      .filter({ hasText: inviteeEmail })
      .filter({ has: page.getByText('used', { exact: true }) }),
  ).toBeVisible()

  // --- Inline role change → effective on the invitee's next request. ---
  await memberRoleSelect.selectOption('viewer')
  await expect(page.getByRole('status').filter({ hasText: 'Role updated.' })).toBeVisible()
  await expect(memberRoleSelect).toHaveValue('viewer')
  const inviteeMe = await request.get('/api/v1/auth/me', {
    headers: { Authorization: `Bearer ${inviteeToken}` },
  })
  expect(inviteeMe.ok()).toBeTruthy()
  const me = (await inviteeMe.json()) as {
    memberships: { organization_id: string; role: string }[]
  }
  const membership = me.memberships.find((m) => m.organization_id === setup.orgId)
  expect(membership?.role).toBe('viewer')

  // --- Removing the last active owner is blocked (409 → alert toast). ---
  await page.getByRole('button', { name: `Remove ${setup.email}` }).click()
  await expect(page.getByRole('dialog', { name: `Remove ${setup.email}?` })).toBeVisible()
  await page.getByRole('button', { name: 'Remove member' }).click()
  await expect(
    page.getByRole('alert').filter({ hasText: 'cannot remove the last active owner' }),
  ).toBeVisible()

  // Dismiss the dialog; the owner is still a member.
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('button', { name: `Remove ${setup.email}` })).toBeVisible()
})