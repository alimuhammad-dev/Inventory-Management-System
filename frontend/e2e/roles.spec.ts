import { expect, test } from '@playwright/test'

/**
 * Phase 7 role-surface E2E (tasks.md §7.2): a warehouse_staff member gets a
 * limited surface — stock operations (adjustment/transfer) stay available,
 * while owner/inventory-manager-only destinations (Import, Team, Settings,
 * Audit log) disappear from the nav and party/order writes are replaced by
 * no-permission states. The server remains the enforcer; the full 6-role x
 * operation matrix is proven by backend test_permission_matrix.py.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

test('warehouse_staff: stock writes available, other surfaces limited', async ({ page, request }) => {
  const ownerEmail = uniqueEmail()
  const staffEmail = uniqueEmail()

  // Owner + organization + warehouse_staff invitation via the API (the UI
  // invitation dialog is covered by team.spec.ts).
  const ownerRegister = await request.post('/api/v1/auth/register', {
    data: { email: ownerEmail, password: 'CorrectHorse9!' },
  })
  expect(ownerRegister.ok()).toBeTruthy()
  const owner = (await ownerRegister.json()) as { access_token: string }
  const ownerHeaders = { Authorization: `Bearer ${owner.access_token}` }

  const orgResponse = await request.post('/api/v1/organizations', {
    headers: ownerHeaders,
    data: { name: `E2E WH Staff Org ${Date.now()}`, currency: 'USD', timezone: 'UTC' },
  })
  expect(orgResponse.ok()).toBeTruthy()
  const organization = (await orgResponse.json()) as { id: string }

  const inviteResponse = await request.post(`/api/v1/organizations/${organization.id}/invitations`, {
    headers: { ...ownerHeaders, 'X-Organization-Id': organization.id },
    data: { email: staffEmail, role: 'warehouse_staff' },
  })
  expect(inviteResponse.ok()).toBeTruthy()
  const invitation = (await inviteResponse.json()) as { token: string | null }
  expect(invitation.token).toBeTruthy()

  const staffRegister = await request.post('/api/v1/auth/register', {
    data: { email: staffEmail, password: 'StaffPass1234!' },
  })
  expect(staffRegister.ok()).toBeTruthy()
  const staff = (await staffRegister.json()) as { access_token: string }
  const acceptResponse = await request.post('/api/v1/invitations/accept', {
    headers: { Authorization: `Bearer ${staff.access_token}` },
    data: { token: invitation.token },
  })
  expect(acceptResponse.ok()).toBeTruthy()

  // UI: the warehouse staff member signs in.
  await page.goto('/login')
  await page.getByLabel('Email').fill(staffEmail)
  await page.getByLabel('Password').fill('StaffPass1234!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)

  // Nav surface (scoped to the main navigation to avoid dashboard matches):
  // stock and order pages are present; owner/im-only destinations are absent.
  const nav = page.getByRole('navigation', { name: 'Main navigation' })
  await expect(nav.getByRole('link', { name: 'Inventory' })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'Purchase orders' })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'Sales orders' })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'Import' })).toHaveCount(0)
  await expect(nav.getByRole('link', { name: 'Team' })).toHaveCount(0)
  await expect(nav.getByRole('link', { name: 'Settings' })).toHaveCount(0)
  await expect(nav.getByRole('link', { name: 'Audit log' })).toHaveCount(0)

  // Inventory: stock writes (adjustment/transfer) are available to this role.
  await nav.getByRole('link', { name: 'Inventory' }).click()
  await expect(page.getByRole('link', { name: 'New adjustment' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'New transfer' })).toBeVisible()

  // Suppliers: read-only — no create card, a no-permission notice instead.
  await nav.getByRole('link', { name: 'Suppliers' }).click()
  await expect(
    page.getByText("You don't have permission to create or edit suppliers."),
  ).toBeVisible()
  await expect(page.getByText('New supplier', { exact: true })).toHaveCount(0)

  // Purchase orders / sales orders: read-only lists for this role.
  await nav.getByRole('link', { name: 'Purchase orders' }).click()
  await expect(page.getByRole('link', { name: 'New purchase order' })).toHaveCount(0)
  await nav.getByRole('link', { name: 'Sales orders' }).click()
  await expect(page.getByRole('link', { name: 'New sales order' })).toHaveCount(0)
})