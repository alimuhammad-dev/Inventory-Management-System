import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser } from '@playwright/test'

/**
 * Phase 6.2 dashboard E2E (tasks.md §6.2, spec §5.10), against the real API:
 *  1. Owner signs in → /app shows the dashboard with unit-safe metrics from
 *     real stock activity (adjustment +8 then -3 → 5 pcs on hand, estimated
 *     value USD 50 at cost 10.00, no reorder rule → 0 low · 0 out).
 *  2. Filters are URL-carried (spec §5.10.1(5)): a preset click and a
 *     warehouse selection write from/to/warehouseId into the URL.
 *  3. A viewer opens the captured URL in a fresh session and sees the
 *     exact same numbers — the shared link reproduces the view.
 *
 * Identity/catalog setup goes through the API (covered by the earlier phase
 * specs); only the dashboard surface drives the UI.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

interface OrgSetup {
  email: string
  orgHeaders: Record<string, string>
  sku: string
  variantId: string
  warehouseId: string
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
  const orgHeaders = { ...headers, 'X-Organization-Id': organization.id }

  const categoryResponse = await request.post('/api/v1/categories', {
    headers: orgHeaders,
    data: { name: `E2E ${label} Category ${Date.now()}` },
  })
  expect(categoryResponse.ok()).toBeTruthy()
  const category = (await categoryResponse.json()) as { id: string }

  const unitResponse = await request.post('/api/v1/units', {
    headers: orgHeaders,
    data: { code: 'pcs', name: 'Pieces', precision: 0 },
  })
  expect(unitResponse.ok()).toBeTruthy()
  const unit = (await unitResponse.json()) as { id: string }

  const sku = `E2E-${label}-SKU-${Date.now()}`
  const productResponse = await request.post('/api/v1/products', {
    headers: orgHeaders,
    data: {
      category_id: category.id,
      name: `E2E ${label} Widget ${Date.now()}`,
      attributes: {},
      variants: [{ sku, unit_id: unit.id, cost_price: '10.00', sale_price: '20.00' }],
    },
  })
  expect(productResponse.ok()).toBeTruthy()
  const product = (await productResponse.json()) as { variants: { id: string }[] }

  const warehouseResponse = await request.post('/api/v1/warehouses', {
    headers: orgHeaders,
    data: { code: 'MAIN', name: 'Main depot' },
  })
  expect(warehouseResponse.ok()).toBeTruthy()
  const warehouse = (await warehouseResponse.json()) as { id: string }

  return {
    email,
    orgHeaders,
    sku,
    variantId: product.variants[0].id,
    warehouseId: warehouse.id,
  }
}

test('dashboard shows unit-safe metrics and reproduces via a shared URL', async ({
  page,
  request,
  browser,
}) => {
  const setup = await bootstrap(request, 'DASH')
  const orgId = setup.orgHeaders['X-Organization-Id']

  // Opening stock: +8 then -3 → on_hand 5, estimated value 5 × 10.00 = USD 50.
  for (const quantity of ['8', '-3']) {
    const adjust = await request.post('/api/v1/inventory/adjustments', {
      headers: { ...setup.orgHeaders, 'Idempotency-Key': crypto.randomUUID() },
      data: {
        reason: 'opening_balance',
        lines: [{ variant_id: setup.variantId, warehouse_id: setup.warehouseId, quantity }],
      },
    })
    expect(adjust.ok()).toBeTruthy()
  }

  // --- Owner: sign in → dashboard. ---
  await page.goto('/login')
  await page.getByLabel('Email').fill(setup.email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()

  // Metric cards: unit-safe on hand, estimated value, alert counts.
  const metric = (text: string | RegExp) => page.locator('div.text-2xl').filter({ hasText: text })
  await expect(metric(/^1$/)).toBeVisible() // Active SKUs
  await expect(metric('5 pcs')).toBeVisible()
  await expect(metric('USD 50')).toBeVisible()
  await expect(metric('0 low · 0 out')).toBeVisible()
  await expect(page.getByText('not accounting-grade COGS')).toBeVisible()

  // Recent movements list both adjustments; the trend chart rendered.
  const movementRows = page.getByRole('row').filter({ hasText: setup.sku })
  await expect(movementRows).toHaveCount(2)
  await expect(movementRows.getByText('8', { exact: true })).toBeVisible()
  await expect(movementRows.getByText('-3', { exact: true })).toBeVisible()
  await expect(
    page.getByRole('img', { name: 'Daily inbound and outbound movement quantities' }),
  ).toBeVisible()

  // --- URL-carried filters (spec §5.10.1(5)). ---
  await page.getByRole('button', { name: 'Last 7 days' }).click()
  await expect(page).toHaveURL(/from=/)
  await expect(page).toHaveURL(/to=/)
  await page.getByLabel('Filter by warehouse').selectOption({ label: 'MAIN — Main depot' })
  await expect(page).toHaveURL(/warehouseId=/)
  const sharedUrl = page.url()

  // --- Viewer: invited via API, opens the captured URL in a fresh session. ---
  const viewerEmail = uniqueEmail()
  const invitation = await request.post(`/api/v1/organizations/${orgId}/invitations`, {
    headers: setup.orgHeaders,
    data: { email: viewerEmail, role: 'viewer' },
  })
  expect(invitation.ok()).toBeTruthy()
  const { token } = (await invitation.json()) as { token: string }
  const viewerRegister = await request.post('/api/v1/auth/register', {
    data: { email: viewerEmail, password: 'CorrectHorse9!' },
  })
  expect(viewerRegister.ok()).toBeTruthy()
  const { access_token: viewerToken } = (await viewerRegister.json()) as { access_token: string }
  const accept = await request.post('/api/v1/invitations/accept', {
    headers: { Authorization: `Bearer ${viewerToken}` },
    data: { token },
  })
  expect(accept.ok()).toBeTruthy()

  const viewerContext = await browser.newContext()
  const viewerPage = await viewerContext.newPage()
  try {
    await viewerPage.goto('/login')
    await viewerPage.getByLabel('Email').fill(viewerEmail)
    await viewerPage.getByLabel('Password').fill('CorrectHorse9!')
    await viewerPage.getByRole('button', { name: 'Sign in' }).click()
    await expect(viewerPage).toHaveURL(/\/app$/)
    await viewerPage.goto(sharedUrl)
    const viewerMetric = (text: string) =>
      viewerPage.locator('div.text-2xl').filter({ hasText: text })
    await expect(viewerMetric('5 pcs')).toBeVisible()
    await expect(viewerMetric('USD 50')).toBeVisible()
    await expect(
      viewerPage.getByRole('img', { name: 'Daily inbound and outbound movement quantities' }),
    ).toBeVisible()
  } finally {
    await viewerContext.close()
  }
})