import { expect, test } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'

/**
 * Phase 7 tenant-switching E2E (tasks.md §7.2): one user owns two
 * organizations, each with its own catalog. The SAME SKU is created
 * independently in both tenants (overlapping SKUs, AGENTS.md section 11) —
 * the organization switcher swaps the active tenant and every list refetches
 * scoped to that tenant only; no data leaks across the boundary.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

interface Tenant {
  id: string
  name: string
  productName: string
}

async function createTenant(
  request: APIRequestContext,
  headers: Record<string, string>,
  label: string,
  sku: string,
): Promise<Tenant> {
  const orgResponse = await request.post('/api/v1/organizations', {
    headers,
    data: { name: `E2E Switch ${label} Org ${Date.now()}`, currency: 'USD', timezone: 'UTC' },
  })
  expect(orgResponse.ok()).toBeTruthy()
  const organization = (await orgResponse.json()) as { id: string; name: string }

  const orgHeaders = { ...headers, 'X-Organization-Id': organization.id }
  const categoryResponse = await request.post('/api/v1/categories', {
    headers: orgHeaders,
    data: { name: `Switch ${label} root` },
  })
  expect(categoryResponse.ok()).toBeTruthy()
  const category = (await categoryResponse.json()) as { id: string }

  const unitResponse = await request.post('/api/v1/units', {
    headers: orgHeaders,
    data: { code: 'pcs', name: 'Pieces', precision: 0 },
  })
  expect(unitResponse.ok()).toBeTruthy()
  const unit = (await unitResponse.json()) as { id: string }

  const productName = `Switch ${label} Widget ${Date.now()}`
  const productResponse = await request.post('/api/v1/products', {
    headers: orgHeaders,
    data: {
      category_id: category.id,
      name: productName,
      attributes: {},
      variants: [{ sku, unit_id: unit.id, cost_price: '1.00', sale_price: '2.00' }],
    },
  })
  expect(productResponse.ok()).toBeTruthy()

  return { id: organization.id, name: organization.name, productName }
}

test('tenant switching: two orgs, overlapping SKUs, isolated catalogs', async ({ page, request }) => {
  const email = uniqueEmail()
  const register = await request.post('/api/v1/auth/register', {
    data: { email, password: 'CorrectHorse9!' },
  })
  expect(register.ok()).toBeTruthy()
  const { access_token } = (await register.json()) as { access_token: string }
  const headers = { Authorization: `Bearer ${access_token}` }

  // The same SKU exists independently in both tenants.
  const sku = `SHARED-${Date.now()}`
  const tenantA = await createTenant(request, headers, 'Alpha', sku)
  const tenantB = await createTenant(request, headers, 'Beta', sku)

  // UI: sign in — the shell starts on one of the two memberships.
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)

  const switcher = page.getByLabel('Organization')
  const initialValue = await switcher.inputValue()
  const active = initialValue === tenantA.id ? tenantA : tenantB
  const other = active === tenantA ? tenantB : tenantA

  // The active tenant's catalog: only its own product is visible.
  await page.getByRole('link', { name: 'Products' }).click()
  await expect(page.getByRole('link', { name: active.productName })).toBeVisible()
  await expect(page.getByRole('link', { name: other.productName })).toHaveCount(0)

  // Switch to the other tenant — the list refetches scoped to it alone.
  await switcher.selectOption({ label: other.name })
  await expect(switcher).toHaveValue(other.id)
  await expect(page.getByRole('link', { name: other.productName })).toBeVisible()
  await expect(page.getByRole('link', { name: active.productName })).toHaveCount(0)

  // Switch back — the first tenant's data is intact.
  await switcher.selectOption({ label: active.name })
  await expect(switcher).toHaveValue(active.id)
  await expect(page.getByRole('link', { name: active.productName })).toBeVisible()
  await expect(page.getByRole('link', { name: other.productName })).toHaveCount(0)
})