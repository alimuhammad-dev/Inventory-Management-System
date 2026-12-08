import { expect, test } from '@playwright/test'

/**
 * Phase 4 inventory E2E (tasks.md §4.7), against the real API:
 *  1. Opening balance posted from the product page's per-variant
 *     "Adjust stock" action — the adjustment form arrives prefilled.
 *  2. Transfer between warehouses updates both levels atomically.
 *  3. Movement history records adjustment + transfer_out + transfer_in,
 *     oldest first (append-only).
 *  4. Overdrawing the source rejects the whole transfer with the
 *     insufficient-stock error and changes nothing.
 *
 * Catalog/identity setup goes through the API (the UI paths for those are
 * covered by the Phase 2/3 specs); only the inventory surface drives the UI.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

test('owner posts opening balance → transfer → history → insufficient stock rejection', async ({
  page,
  request,
}) => {
  const email = uniqueEmail()
  const productName = `E2E Widget ${Date.now()}`
  const sku = `E2E-SKU-${Date.now()}`

  // --- API dance: identity, catalog, and two warehouses. ---
  const register = await request.post('/api/v1/auth/register', {
    data: { email, password: 'CorrectHorse9!' },
  })
  expect(register.ok()).toBeTruthy()
  const { access_token } = (await register.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }

  const orgResponse = await request.post('/api/v1/organizations', {
    headers,
    data: { name: `E2E Inventory Org ${Date.now()}`, currency: 'USD', timezone: 'UTC' },
  })
  expect(orgResponse.ok()).toBeTruthy()
  const organization = (await orgResponse.json()) as { id: string }
  const orgHeaders = { ...headers, 'X-Organization-Id': organization.id }

  const categoryResponse = await request.post('/api/v1/categories', {
    headers: orgHeaders,
    data: { name: `E2E Category ${Date.now()}` },
  })
  expect(categoryResponse.ok()).toBeTruthy()
  const category = (await categoryResponse.json()) as { id: string }

  const unitResponse = await request.post('/api/v1/units', {
    headers: orgHeaders,
    data: { code: 'pcs', name: 'Pieces', precision: 0 },
  })
  expect(unitResponse.ok()).toBeTruthy()
  const unit = (await unitResponse.json()) as { id: string }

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
  const variantId = product.variants[0].id

  const mainResponse = await request.post('/api/v1/warehouses', {
    headers: orgHeaders,
    data: { code: 'MAIN', name: 'Main depot' },
  })
  expect(mainResponse.ok()).toBeTruthy()
  const depotResponse = await request.post('/api/v1/warehouses', {
    headers: orgHeaders,
    data: { code: 'DEPOT', name: 'Satellite depot' },
  })
  expect(depotResponse.ok()).toBeTruthy()

  // --- UI: sign in and open the product. ---
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)

  await page.getByRole('link', { name: 'Products', exact: true }).click()
  await page.getByRole('link', { name: productName, exact: true }).click()
  await expect(page.getByRole('heading', { name: productName })).toBeVisible()

  // --- Opening balance from the variant row: the form arrives prefilled. ---
  await page.getByRole('button', { name: `Adjust stock for ${sku}`, exact: true }).click()
  await expect(page).toHaveURL(/\/app\/inventory\/adjust/)
  await expect(page.locator('#adjust-line-0-product')).toHaveValue(product.id)
  await expect(page.locator('#adjust-line-0-variant')).toHaveValue(variantId)
  await page.locator('#adjust-line-0-warehouse').selectOption({ label: 'MAIN — Main depot' })
  await page.locator('#adjust-line-0-quantity').fill('10')
  await page.getByRole('button', { name: 'Review adjustment' }).click()
  const adjustDialog = page.getByRole('dialog')
  await expect(adjustDialog).toContainText(sku)
  await adjustDialog.getByRole('button', { name: 'Confirm adjustment' }).click()
  await expect(page).toHaveURL(/\/app\/inventory$/)
  await expect(page.getByRole('cell', { name: '10 pcs', exact: true })).toBeVisible()

  // --- Transfer 4 units MAIN → DEPOT. ---
  await page.getByRole('link', { name: 'New transfer', exact: true }).click()
  await expect(page).toHaveURL(/\/app\/inventory\/transfer$/)
  await page.locator('#transfer-source').selectOption({ label: 'MAIN — Main depot' })
  await page.locator('#transfer-destination').selectOption({ label: 'DEPOT — Satellite depot' })
  await page.locator('#transfer-line-0-product').selectOption({ label: productName })
  await page.locator('#transfer-line-0-variant').selectOption({ label: sku })
  await page.locator('#transfer-line-0-quantity').fill('4')
  await page.getByRole('button', { name: 'Review transfer' }).click()
  const transferDialog = page.getByRole('dialog')
  await expect(transferDialog).toContainText(sku)
  await transferDialog.getByRole('button', { name: 'Confirm transfer' }).click()
  await expect(page).toHaveURL(/\/app\/inventory$/)
  await expect(page.getByRole('cell', { name: '6 pcs', exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: '4 pcs', exact: true })).toBeVisible()

  // --- History: all three movements, oldest first (append-only). ---
  await page.getByRole('link', { name: 'Movement history', exact: true }).click()
  await expect(page).toHaveURL(/\/app\/inventory\/movements$/)
  const historyRows = page.getByRole('row')
  // Row 0 is the header; data rows follow in occurred order. The transfer pair
  // shares one transaction timestamp, so their relative order is arbitrary
  // (spec §5.7.1(5) mandates ordering by occurrence only) — assert both are
  // present after the adjustment. The Reference column repeats the type, so
  // assert on rows instead of bare cells.
  await expect(historyRows).toHaveCount(4)
  await expect(historyRows.nth(1)).toContainText('adjustment')
  const pair = `${await historyRows.nth(2).innerText()} ${await historyRows.nth(3).innerText()}`
  expect(pair).toContain('transfer_out')
  expect(pair).toContain('transfer_in')

  // --- Overdraft: 8 units from a source holding 6 rejects atomically. ---
  await page.getByRole('link', { name: 'Inventory', exact: true }).click()
  await page.getByRole('link', { name: 'New transfer', exact: true }).click()
  await page.locator('#transfer-source').selectOption({ label: 'MAIN — Main depot' })
  await page.locator('#transfer-destination').selectOption({ label: 'DEPOT — Satellite depot' })
  await page.locator('#transfer-line-0-product').selectOption({ label: productName })
  await page.locator('#transfer-line-0-variant').selectOption({ label: sku })
  await page.locator('#transfer-line-0-quantity').fill('8')
  await page.getByRole('button', { name: 'Review transfer' }).click()
  const rejectDialog = page.getByRole('dialog')
  await rejectDialog.getByRole('button', { name: 'Confirm transfer' }).click()
  // The API error surfaces in the dialog and nothing changes.
  await expect(rejectDialog.getByRole('alert')).toContainText(/6\.000000 available/)
  await rejectDialog.getByRole('button', { name: 'Cancel' }).click()
  await page.getByRole('link', { name: 'Inventory', exact: true }).click()
  await expect(page.getByRole('cell', { name: '6 pcs', exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: '4 pcs', exact: true })).toBeVisible()
})