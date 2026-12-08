import { expect, test } from '@playwright/test'

/**
 * Phase 3 catalog E2E (tasks.md §3.7), against the real API:
 *  1. Owner builds a category with an attribute definition and a unit, then
 *     creates a product with a variant — dynamic attribute fields come from
 *     the category's definitions.
 *  2. A viewer (invited via the dev-token invitation API, then accepting)
 *     sees the read-only surface: data renders, write controls are absent,
 *     and no-permission notices explain why.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

test('owner creates category → attribute definition → unit → product with variant', async ({ page }) => {
  const email = uniqueEmail()
  const organizationName = `E2E Catalog Org ${Date.now()}`
  const sku = `E2E-${Date.now()}`

  // Register → onboarding → shell (same entry path as the Phase 2 smoke).
  await page.goto('/')
  await page.getByRole('link', { name: 'Create an account' }).click()
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page).toHaveURL(/\/onboarding$/)
  await page.getByLabel('Organization name').fill(organizationName)
  await page.getByLabel('Industry (optional)').fill('Retail')
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByLabel('Currency').selectOption('USD')
  await page.getByLabel('Timezone').selectOption('UTC')
  await page.getByRole('button', { name: 'Create organization' }).click()
  await expect(page).toHaveURL(/\/app$/)

  // Categories: a root category, then a child under it.
  await page.getByRole('link', { name: 'Categories' }).click()
  await expect(page).toHaveURL(/\/app\/categories$/)
  await page.locator('#new-category-name').fill('Electronics')
  await page.getByRole('button', { name: 'Create category' }).click()
  // The form resets after a successful create — wait for that before typing
  // the next category, or form.reset() would wipe this fill.
  await expect(page.locator('#new-category-name')).toHaveValue('')
  await page.locator('#new-category-name').fill('Laptops')
  await page.locator('#new-category-parent').selectOption({ label: 'Electronics' })
  await page.getByRole('button', { name: 'Create category' }).click()
  await expect(page.getByText('Laptops', { exact: true })).toBeVisible()

  // Attribute definition on the child category — it drives the dynamic field
  // on the product form below.
  const laptopsRow = page.getByText('Laptops', { exact: true }).locator('..')
  await laptopsRow.getByRole('button', { name: 'Attributes' }).click()
  await page.locator('#attr-key').fill('brand')
  await page.locator('#attr-label').fill('Brand')
  await page.locator('#attr-type').selectOption('text')
  await page.locator('#attr-required').check()
  await page.getByRole('button', { name: 'Add attribute' }).click()
  await expect(page.getByText('brand', { exact: true })).toBeVisible()

  // Unit of measure (required by variants).
  await page.locator('#unit-code').fill('pcs')
  await page.locator('#unit-name').fill('Pieces')
  await page.getByRole('button', { name: 'Add unit' }).click()
  await expect(page.getByText('pcs', { exact: true })).toBeVisible()

  // Product with one variant. Opening stock is deliberately absent from the
  // form — it belongs to a stock adjustment (inventory phase).
  await page.getByRole('link', { name: 'Products' }).click()
  // "New product" is a Button asChild over a Link — accessible role is link.
  await page.getByRole('link', { name: 'New product' }).click()
  await expect(page).toHaveURL(/\/app\/products\/new$/)
  await page.locator('#product-category').selectOption({ label: '— Laptops' })
  await page.locator('#product-name').fill('ThinkPad X1 Carbon')
  await page.locator('#attribute-brand').fill('Lenovo')
  await page.locator('#variant-sku-0').fill(sku)
  await page.locator('#variant-unit-0').selectOption({ label: 'pcs — Pieces' })
  await page.locator('#variant-cost-0').fill('1200.00')
  await page.locator('#variant-sale-0').fill('1499.00')
  await page.getByRole('button', { name: 'Create product' }).click()

  // Detail renders the created product with its variant and typed attribute.
  await expect(page.getByRole('heading', { name: 'ThinkPad X1 Carbon' })).toBeVisible()
  // Exact cell match — the SKU is also a substring of the owner's sidebar email.
  await expect(page.getByRole('cell', { name: sku, exact: true })).toBeVisible()
  await expect(page.getByText('Lenovo')).toBeVisible()
})

test('viewer sees a read-only catalog with no-permission states', async ({ page, request }) => {
  const ownerEmail = uniqueEmail()
  const viewerEmail = uniqueEmail()

  // Owner identity + organization via API (the UI path is covered above).
  const ownerRegister = await request.post('/api/v1/auth/register', {
    data: { email: ownerEmail, password: 'CorrectHorse9!' },
  })
  expect(ownerRegister.ok()).toBeTruthy()
  const owner = (await ownerRegister.json()) as { access_token: string }
  const ownerHeaders = { Authorization: `Bearer ${owner.access_token}` }

  const orgResponse = await request.post('/api/v1/organizations', {
    headers: ownerHeaders,
    data: { name: `Viewer Org ${Date.now()}`, currency: 'USD', timezone: 'UTC' },
  })
  expect(orgResponse.ok()).toBeTruthy()
  const organization = (await orgResponse.json()) as { id: string }

  // Invite a viewer; ENV=development returns the raw token in the response.
  const inviteResponse = await request.post(`/api/v1/organizations/${organization.id}/invitations`, {
    headers: { ...ownerHeaders, 'X-Organization-Id': organization.id },
    data: { email: viewerEmail, role: 'viewer' },
  })
  expect(inviteResponse.ok()).toBeTruthy()
  const invitation = (await inviteResponse.json()) as { token: string | null }
  expect(invitation.token).toBeTruthy()

  // Viewer registers and accepts the invitation via API.
  const viewerRegister = await request.post('/api/v1/auth/register', {
    data: { email: viewerEmail, password: 'ViewerPass1234!' },
  })
  expect(viewerRegister.ok()).toBeTruthy()
  const viewer = (await viewerRegister.json()) as { access_token: string }
  const acceptResponse = await request.post('/api/v1/invitations/accept', {
    headers: { Authorization: `Bearer ${viewer.access_token}` },
    data: { token: invitation.token },
  })
  expect(acceptResponse.ok()).toBeTruthy()

  // UI: the viewer signs in and gets the read-only surface.
  await page.goto('/login')
  await page.getByLabel('Email').fill(viewerEmail)
  await page.getByLabel('Password').fill('ViewerPass1234!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)

  // Products: reads work (empty state renders), writes are gated.
  await page.getByRole('link', { name: 'Products' }).click()
  await expect(page.getByText('No products yet')).toBeVisible()
  await expect(page.getByRole('button', { name: 'New product' })).toHaveCount(0)
  await expect(page.getByText("You don't have permission to create or edit products.")).toBeVisible()

  // Categories.
  await page.getByRole('link', { name: 'Categories' }).click()
  await expect(page.getByText('No categories yet')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create category' })).toHaveCount(0)
  await expect(page.getByText("You don't have permission to create or edit categories.")).toBeVisible()

  // Warehouses.
  await page.getByRole('link', { name: 'Warehouses' }).click()
  await expect(page.getByText('No warehouses yet')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create warehouse' })).toHaveCount(0)
  await expect(page.getByText("You don't have permission to create or edit warehouses.")).toBeVisible()

  // Suppliers.
  await page.getByRole('link', { name: 'Suppliers' }).click()
  await expect(page.getByText('No suppliers yet')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create supplier' })).toHaveCount(0)
  await expect(page.getByText("You don't have permission to create or edit suppliers.")).toBeVisible()

  // Customers.
  await page.getByRole('link', { name: 'Customers' }).click()
  await expect(page.getByText('No customers yet')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create customer' })).toHaveCount(0)
  await expect(page.getByText("You don't have permission to create or edit customers.")).toBeVisible()
})