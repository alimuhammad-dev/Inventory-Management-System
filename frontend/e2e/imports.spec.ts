import { expect, test } from '@playwright/test'
import type { APIRequestContext, Browser, Page } from '@playwright/test'

/**
 * Phase 6.4 CSV import wizard E2E (tasks.md §6.4, spec §5.11), against the
 * real API:
 *  1. Client-side pre-check: a .txt is rejected in the browser, no request.
 *  2. Upload → preview: spreadsheet-style row numbers + per-row reasons;
 *     the pending job is URL-carried (?job=).
 *  3. A second tab opens the same pending job and commits it → result
 *     counts; the valid product lands in the catalog (API-verified).
 *  4. The stale first tab re-commits the same job → the server's 409
 *     import_stale is surfaced in the UI — never a false success.
 *  5. A viewer sees no Import nav item and the no-permission state.
 *
 * Identity/catalog setup goes through the API; only the wizard drives the UI.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

interface OrgSetup {
  email: string
  orgId: string
  orgHeaders: Record<string, string>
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
    data: { name: 'Apparel' },
  })
  expect(categoryResponse.ok()).toBeTruthy()

  const unitResponse = await request.post('/api/v1/units', {
    headers: orgHeaders,
    data: { code: 'pcs', name: 'Pieces', precision: 0 },
  })
  expect(unitResponse.ok()).toBeTruthy()

  return { email, orgId: organization.id, orgHeaders }
}

async function signIn(page: Page, email: string): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)
}

test('import wizard: preview rows, commit counts, re-commit 409, viewer gated', async ({
  page,
  request,
  context,
  browser,
}) => {
  const setup = await bootstrap(request, 'IMP')
  const csv =
    'sku,product_name,category_path,unit_code,cost_price,sale_price\r\n' +
    'IMP-NEW-1,Imported Widget,Apparel,pcs,5.00,9.99\r\n' +
    'IMP-BAD-1,Bad Row,Missing,pcs,1.00,2.00\r\n'

  // --- Owner: sign in → wizard. ---
  await signIn(page, setup.email)
  await page.goto('/app/imports')
  await expect(page.getByRole('heading', { name: 'Import products' })).toBeVisible()

  // --- Client-side pre-check: .txt never leaves the browser. ---
  await page.getByLabel('CSV file').setInputFiles({
    name: 'products.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('sku\nX', 'utf8'),
  })
  await expect(page.getByText('Only .csv files are supported.')).toBeVisible()

  // --- Upload → preview with row numbers and reasons. ---
  await page.getByLabel('CSV file').setInputFiles({
    name: 'products.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(csv, 'utf8'),
  })
  await page.getByRole('button', { name: 'Preview import' }).click()
  await expect(page).toHaveURL(/imports\?job=/)
  await expect(page.getByText('products.csv').first()).toBeVisible()
  await expect(page.getByText('1 valid')).toBeVisible()
  await expect(page.getByText('1 invalid')).toBeVisible()
  // Row 2 imports cleanly as a create; row 3 reports the missing category.
  await expect(page.getByRole('row').filter({ hasText: 'create' })).toBeVisible()
  await expect(
    page.getByText('category does not exist in this organization'),
  ).toBeVisible()
  const jobUrl = page.url()

  // --- Second tab opens the same pending job and commits it. ---
  const page2 = await context.newPage()
  await page2.goto(jobUrl)
  await expect(page2.getByRole('button', { name: 'Commit import' })).toBeVisible()
  await page2.getByRole('button', { name: 'Commit import' }).click()
  await page2.getByRole('button', { name: 'Apply import' }).click()
  await expect(page2.getByText('Import applied')).toBeVisible()
  await expect(page2.getByText('1 created')).toBeVisible()
  await expect(page2.getByText('0 updated')).toBeVisible()
  await expect(page2.getByText('1 skipped')).toBeVisible()
  await expect(page2.getByText('0 failed')).toBeVisible()

  // The valid product landed in the catalog; the invalid row did not.
  const products = await request.get('/api/v1/products', { headers: setup.orgHeaders })
  expect(products.ok()).toBeTruthy()
  const items = (await products.json()) as { items: { name: string }[] }
  expect(items.items.some((item) => item.name === 'Imported Widget')).toBeTruthy()
  expect(items.items.every((item) => item.name !== 'Bad Row')).toBeTruthy()

  // --- Stale first tab re-commits the same job → 409 import_stale surfaced. ---
  await page.getByRole('button', { name: 'Commit import' }).click()
  await page.getByRole('button', { name: 'Apply import' }).click()
  await expect(page.getByText('import job is not awaiting commit')).toBeVisible()

  // --- Job history lists the committed import. ---
  await expect(
    page.getByRole('row').filter({ hasText: 'products.csv' }).first(),
  ).toBeVisible()

  await page2.close()

  // --- Viewer: no Import nav item, no-permission state on the page. ---
  const viewerEmail = uniqueEmail()
  const invitation = await request.post(`/api/v1/organizations/${setup.orgId}/invitations`, {
    headers: setup.orgHeaders,
    data: { email: viewerEmail, role: 'viewer' },
  })
  expect(invitation.ok()).toBeTruthy()
  const { token } = (await invitation.json()) as { token: string }
  const viewerRegister = await request.post('/api/v1/auth/register', {
    data: { email: viewerEmail, password: 'CorrectHorse9!' },
  })
  expect(viewerRegister.ok()).toBeTruthy()
  const { access_token: viewerToken } = (await viewerRegister.json()) as {
    access_token: string
  }
  const accept = await request.post('/api/v1/invitations/accept', {
    headers: { Authorization: `Bearer ${viewerToken}` },
    data: { token },
  })
  expect(accept.ok()).toBeTruthy()

  const viewerContext = await browser.newContext()
  const viewerPage = await viewerContext.newPage()
  try {
    await signIn(viewerPage, viewerEmail)
    await expect(viewerPage.getByRole('link', { name: 'Import' })).toHaveCount(0)
    await viewerPage.goto('/app/imports')
    await expect(
      viewerPage.getByText("You don't have permission to run CSV imports"),
    ).toBeVisible()
  } finally {
    await viewerContext.close()
  }
})