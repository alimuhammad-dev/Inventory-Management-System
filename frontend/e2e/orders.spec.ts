import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'

/**
 * Phase 5 orders E2E (tasks.md §5.5), against the real API:
 *  1. Purchase order: create draft → submit → partial receive → stock
 *     increased and outstanding reduced; over-receipt rejected with the
 *     outstanding detail and nothing changes.
 *  2. Sales order: create draft → confirm → partial fulfill → stock
 *     decreased; insufficient stock rejects the whole fulfillment with
 *     the available-quantity detail and nothing is deducted.
 *
 * Catalog/identity setup goes through the API (covered by the earlier
 * phase specs); only the orders surface drives the UI.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

interface OrgSetup {
  email: string
  orgHeaders: Record<string, string>
  productName: string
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

  const productName = `E2E ${label} Widget ${Date.now()}`
  const sku = `E2E-${label}-SKU-${Date.now()}`
  const productResponse = await request.post('/api/v1/products', {
    headers: orgHeaders,
    data: {
      category_id: category.id,
      name: productName,
      attributes: {},
      variants: [{ sku, unit_id: unit.id, cost_price: '10.00', sale_price: '20.00' }],
    },
  })
  expect(productResponse.ok()).toBeTruthy()
  const product = (await productResponse.json()) as { id: string; variants: { id: string }[] }

  const warehouseResponse = await request.post('/api/v1/warehouses', {
    headers: orgHeaders,
    data: { code: 'MAIN', name: 'Main depot' },
  })
  expect(warehouseResponse.ok()).toBeTruthy()
  const warehouse = (await warehouseResponse.json()) as { id: string }

  return {
    email,
    orgHeaders,
    productName,
    sku,
    variantId: product.variants[0].id,
    warehouseId: warehouse.id,
  }
}

test('owner creates PO → submits → partial receive → over-receipt rejected', async ({
  page,
  request,
}) => {
  const setup = await bootstrap(request, 'PO')
  const supplierName = `E2E PO Supplier ${Date.now()}`
  const supplierResponse = await request.post('/api/v1/suppliers', {
    headers: setup.orgHeaders,
    data: { name: supplierName },
  })
  expect(supplierResponse.ok()).toBeTruthy()

  // --- UI: sign in. ---
  await page.goto('/login')
  await page.getByLabel('Email').fill(setup.email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)

  // --- Create the draft (no stock change yet). ---
  await page.getByRole('link', { name: 'Purchase orders' }).click()
  await expect(page).toHaveURL(/\/app\/purchase-orders$/)
  await page.getByRole('link', { name: 'New purchase order' }).click()
  await page.locator('#po-supplier').selectOption({ label: supplierName })
  await page.locator('#po-line-0-product').selectOption({ label: setup.productName })
  await page.locator('#po-line-0-variant').selectOption({ label: setup.sku })
  await page.locator('#po-line-0-quantity').fill('10')
  await page.locator('#po-line-0-cost').fill('12.5')
  await page.getByRole('button', { name: 'Create purchase order' }).click()
  await expect(page).toHaveURL(/\/app\/purchase-orders\/[^/]+$/)
  await expect(page.getByRole('heading', { name: supplierName })).toBeVisible()

  const lineRow = page.getByRole('row').filter({ hasText: setup.sku })
  await expect(lineRow).toContainText('10')
  await expect(lineRow).toContainText('12.5')
  await expect(lineRow).toContainText('0')

  // --- Submit: draft → submitted. ---
  await page.getByRole('button', { name: 'Submit', exact: true }).click()
  const submitDialog = page.getByRole('dialog')
  await submitDialog.getByRole('button', { name: 'Submit order' }).click()
  await expect(page.getByText('submitted', { exact: true })).toBeVisible()

  // --- Partial receive: 4 of 10 → stock 4, outstanding 6. ---
  await page.locator('#receive-warehouse').selectOption({ label: 'MAIN — Main depot' })
  await page.getByLabel(`Receive quantity for ${setup.sku}`).fill('4')
  await page.getByRole('button', { name: 'Review receipt' }).click()
  const receiveDialog = page.getByRole('dialog')
  await expect(receiveDialog).toContainText(setup.sku)
  await receiveDialog.getByRole('button', { name: 'Confirm receipt' }).click()
  await expect(page.getByText('partially_received', { exact: true })).toBeVisible()
  await expect(lineRow).toContainText('4')
  await expect(lineRow).toContainText('6')

  // --- Stock increased on the balances page. ---
  await page.getByRole('link', { name: 'Inventory', exact: true }).click()
  await expect(page.getByRole('row').filter({ hasText: setup.sku })).toContainText('4 pcs')

  // --- Over-receipt: 7 against 6 outstanding → rejected with detail. ---
  await page.getByRole('link', { name: 'Purchase orders' }).click()
  await page.getByRole('link', { name: supplierName }).click()
  await page.locator('#receive-warehouse').selectOption({ label: 'MAIN — Main depot' })
  await page.getByLabel(`Receive quantity for ${setup.sku}`).fill('7')
  await page.getByRole('button', { name: 'Review receipt' }).click()
  const rejectDialog = page.getByRole('dialog')
  await rejectDialog.getByRole('button', { name: 'Confirm receipt' }).click()
  await expect(rejectDialog.getByRole('alert')).toContainText(/exceeds the outstanding quantity/)
  await expect(rejectDialog.getByRole('alert')).toContainText(/outstanding 6\.000000/)
  await rejectDialog.getByRole('button', { name: 'Cancel', exact: true }).click()

  // Nothing changed — the failed receipt recorded nothing.
  await page.getByRole('link', { name: 'Inventory', exact: true }).click()
  await expect(page.getByRole('row').filter({ hasText: setup.sku })).toContainText('4 pcs')
})

test('owner creates SO → confirms → partial fulfill → insufficient stock rejected', async ({
  page,
  request,
}) => {
  const setup = await bootstrap(request, 'SO')
  const customerName = `E2E SO Customer ${Date.now()}`
  const customerResponse = await request.post('/api/v1/customers', {
    headers: setup.orgHeaders,
    data: { name: customerName },
  })
  expect(customerResponse.ok()).toBeTruthy()

  // Opening stock: 4 units in MAIN (via the audited adjustment API).
  const adjustResponse = await request.post('/api/v1/inventory/adjustments', {
    headers: { ...setup.orgHeaders, 'Idempotency-Key': crypto.randomUUID() },
    data: {
      reason: 'opening_balance',
      lines: [{ variant_id: setup.variantId, warehouse_id: setup.warehouseId, quantity: '4' }],
    },
  })
  expect(adjustResponse.ok()).toBeTruthy()

  // --- UI: sign in. ---
  await page.goto('/login')
  await page.getByLabel('Email').fill(setup.email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)

  // --- Create the draft (no stock change yet). ---
  await page.getByRole('link', { name: 'Sales orders' }).click()
  await expect(page).toHaveURL(/\/app\/sales-orders$/)
  await page.getByRole('link', { name: 'New sales order' }).click()
  await page.locator('#so-customer').selectOption({ label: customerName })
  await page.locator('#so-line-0-product').selectOption({ label: setup.productName })
  await page.locator('#so-line-0-variant').selectOption({ label: setup.sku })
  await page.locator('#so-line-0-quantity').fill('5')
  // Unit price prefilled from the variant's sale-price snapshot basis.
  await expect(page.locator('#so-line-0-price')).toHaveValue('20.0000')
  await page.getByRole('button', { name: 'Create sales order' }).click()
  await expect(page).toHaveURL(/\/app\/sales-orders\/[^/]+$/)
  await expect(page.getByRole('heading', { name: customerName })).toBeVisible()

  const lineRow = page.getByRole('row').filter({ hasText: setup.sku })
  await expect(lineRow).toContainText('5')

  // --- Confirm: draft → confirmed. ---
  await page.getByRole('button', { name: 'Confirm', exact: true }).click()
  const confirmDialog = page.getByRole('dialog')
  await confirmDialog.getByRole('button', { name: 'Confirm order' }).click()
  await expect(page.getByText('confirmed', { exact: true })).toBeVisible()

  // --- Partial fulfill: 3 of 5 → stock 1, outstanding 2. ---
  await page.locator('#fulfill-warehouse').selectOption({ label: 'MAIN — Main depot' })
  await page.getByLabel(`Fulfill quantity for ${setup.sku}`).fill('3')
  await page.getByRole('button', { name: 'Review fulfillment' }).click()
  const fulfillDialog = page.getByRole('dialog')
  await expect(fulfillDialog).toContainText(setup.sku)
  await fulfillDialog.getByRole('button', { name: 'Confirm fulfillment' }).click()
  await expect(page.getByText('partially_fulfilled', { exact: true })).toBeVisible()
  await expect(lineRow).toContainText('3')

  // --- Stock decreased: 4 − 3 = 1. ---
  await page.getByRole('link', { name: 'Inventory', exact: true }).click()
  await expect(page.getByRole('row').filter({ hasText: setup.sku })).toContainText('1 pcs')

  // --- Insufficient stock: 2 outstanding but only 1 on hand → the whole
  //     fulfillment is rejected with the available detail, nothing deducted. ---
  await page.getByRole('link', { name: 'Sales orders' }).click()
  await page.getByRole('link', { name: customerName }).click()
  await page.locator('#fulfill-warehouse').selectOption({ label: 'MAIN — Main depot' })
  await page.getByLabel(`Fulfill quantity for ${setup.sku}`).fill('2')
  await page.getByRole('button', { name: 'Review fulfillment' }).click()
  const rejectDialog = page.getByRole('dialog')
  await rejectDialog.getByRole('button', { name: 'Confirm fulfillment' }).click()
  await expect(rejectDialog.getByRole('alert')).toContainText(/1\.000000 available/)
  await rejectDialog.getByRole('button', { name: 'Cancel', exact: true }).click()

  // Nothing was deducted.
  await page.getByRole('link', { name: 'Inventory', exact: true }).click()
  await expect(page.getByRole('row').filter({ hasText: setup.sku })).toContainText('1 pcs')
})