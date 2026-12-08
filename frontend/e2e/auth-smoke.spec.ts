import { expect, test } from '@playwright/test'

/**
 * Phase 2 smoke (tasks.md §2.7): register → onboarding → shell renders with
 * the authenticated identity and organization switcher; wrong-password login
 * shows the generic error.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

test('register → onboarding → shell renders with identity and organization switcher', async ({
  page,
}) => {
  const email = uniqueEmail()
  const organizationName = `E2E Warehouse ${Date.now()}`

  await page.goto('/')
  await page.getByRole('link', { name: 'Create an account' }).click()
  await expect(page).toHaveURL(/\/register$/)

  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page).toHaveURL(/\/onboarding$/)

  // Onboarding wizard — step 1: the basics
  await page.getByLabel('Organization name').fill(organizationName)
  await page.getByLabel('Industry (optional)').fill('Retail')
  await page.getByRole('button', { name: 'Continue' }).click()

  // Step 2: currency and timezone
  await page.getByLabel('Currency').selectOption('USD')
  await page.getByLabel('Timezone').selectOption('UTC')
  await page.getByRole('button', { name: 'Create organization' }).click()

  // Shell renders only after identity + organization resolve. The home page
  // is the dashboard (Phase 6.2); the organization name is covered by the
  // switcher assertion below (its profile moves to Settings in 6.6).
  await expect(page).toHaveURL(/\/app$/)
  await expect(page.getByText(email)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()

  // The organization switcher lists the organization we just created
  const switcher = page.getByLabel('Organization')
  await expect(switcher).toBeVisible()
  await expect(switcher.locator(`option:has-text("${organizationName}")`)).toHaveCount(1)
})

test('wrong-password login shows the generic error', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('nobody@example.com')
  await page.getByLabel('Password').fill('WrongPassword123')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('Invalid email or password.')).toBeVisible()
})