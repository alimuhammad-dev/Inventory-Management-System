import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'

/**
 * Phase 6.7 responsive + accessibility E2E (tasks.md §6.7, design §2.1.5),
 * against the real API:
 *  1. Mobile (375×667): the navigation drawer opens, navigates, closes
 *     (link click + Escape); key pages have no horizontal overflow; the
 *     theme toggle flips light/dark both ways.
 *  2. Desktop (1280×720): persistent sidebar, no hamburger.
 *  3. Keyboard: the skip link is the first Tab stop, Enter jumps to the
 *     main landmark, and the next Tab stop shows a visible focus indicator.
 *  4. prefers-reduced-motion: transitions collapse to imperceptible.
 */

const uniqueEmail = (): string =>
  `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`

async function bootstrap(request: APIRequestContext): Promise<string> {
  const email = uniqueEmail()
  const register = await request.post('/api/v1/auth/register', {
    data: { email, password: 'CorrectHorse9!' },
  })
  expect(register.ok()).toBeTruthy()
  const { access_token } = (await register.json()) as { access_token: string }
  const orgResponse = await request.post('/api/v1/organizations', {
    headers: { Authorization: `Bearer ${access_token}` },
    data: { name: `E2E RSP Org ${Date.now()}`, currency: 'USD', timezone: 'UTC' },
  })
  expect(orgResponse.ok()).toBeTruthy()
  return email
}

async function signIn(page: Page, email: string): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill('CorrectHorse9!')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app$/)
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow).toBeLessThanOrEqual(1)
}

async function expectPageFitsViewport(page: Page, path: string): Promise<void> {
  await page.goto(path)
  // networkidle can fire before the auth bootstrap finishes (the page still
  // shows FullPageLoading) — wait for the shell itself instead.
  await expect(page.locator('#main-content')).toBeVisible()
  await expectNoHorizontalOverflow(page)
}

test('mobile: drawer navigation, no horizontal overflow, theme toggle', async ({
  page,
  request,
}) => {
  const email = await bootstrap(request)
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 375, height: 667 })
  await signIn(page, email)

  // --- Drawer opens, navigates, and closes on link click. ---
  await expect(page.getByRole('button', { name: 'Open navigation' })).toBeVisible()
  await page.getByRole('button', { name: 'Open navigation' }).click()
  const drawer = page.getByRole('dialog', { name: 'Main navigation' })
  await expect(drawer).toBeVisible()
  await drawer.getByRole('link', { name: 'Products', exact: true }).click()
  await expect(drawer).toBeHidden()
  await expect(page).toHaveURL(/\/app\/products$/)

  // --- Escape closes the drawer as well. ---
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await expect(drawer).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()

  // --- Key pages fit the 375px viewport. ---
  await expectPageFitsViewport(page, '/app')
  await expectPageFitsViewport(page, '/app/products')
  await expectPageFitsViewport(page, '/app/team')

  // --- Theme toggle flips the dark class both ways. ---
  const isDark = (): Promise<boolean> =>
    page.evaluate(() => document.documentElement.classList.contains('dark'))
  expect(await isDark()).toBe(false)
  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect.poll(isDark, 'dark class applied').toBe(true)
  await page.getByRole('button', { name: 'Switch to light theme' }).click()
  await expect.poll(isDark, 'dark class removed').toBe(false)
})

test('desktop: persistent sidebar, no hamburger', async ({ page, request }) => {
  const email = await bootstrap(request)
  await page.setViewportSize({ width: 1280, height: 720 })
  await signIn(page, email)

  await expect(page.getByRole('button', { name: 'Open navigation' })).toBeHidden()
  const sidebar = page.getByRole('navigation', { name: 'Main navigation' })
  await expect(sidebar).toBeVisible()
  await sidebar.getByRole('link', { name: 'Products', exact: true }).click()
  await expect(page).toHaveURL(/\/app\/products$/)
})

test('keyboard: skip link and visible focus indicators', async ({ page, request }) => {
  const email = await bootstrap(request)
  await page.setViewportSize({ width: 1280, height: 720 })
  await signIn(page, email)
  await page.goto('/app/products')
  // Wait for the shell (auth bootstrap) before driving the keyboard.
  await expect(page.locator('#main-content')).toBeVisible()

  // --- The skip link is the first Tab stop. ---
  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Skip to main content' })).toBeFocused()

  // --- Enter jumps focus to the main landmark. ---
  await page.keyboard.press('Enter')
  await expect(page.locator('#main-content')).toBeFocused()

  // --- The next Tab stop shows a visible focus indicator. ---
  await page.keyboard.press('Tab')
  const focused = await page.evaluate(() => {
    const el = document.activeElement
    if (!(el instanceof HTMLElement)) {
      return null
    }
    const style = getComputedStyle(el)
    return {
      tag: el.tagName,
      focusVisible: el.matches(':focus-visible'),
      outlineStyle: style.outlineStyle,
      boxShadow: style.boxShadow,
    }
  })
  if (!focused) {
    throw new Error('expected an element to be focused after Tab')
  }
  expect(['A', 'BUTTON', 'SELECT', 'INPUT', 'TEXTAREA']).toContain(focused.tag)
  expect(focused.focusVisible).toBe(true)
  expect(
    focused.outlineStyle !== 'none' || focused.boxShadow !== 'none',
    'a visible focus indicator (outline or ring) is required',
  ).toBe(true)
})

test('reduced motion: transitions collapse', async ({ page, request }) => {
  const email = await bootstrap(request)
  await page.setViewportSize({ width: 1280, height: 720 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await signIn(page, email)
  // toHaveURL resolves before the shell commits — wait for the sidebar.
  await expect(page.getByRole('navigation', { name: 'Main navigation' })).toBeVisible()

  const duration = await page.evaluate(() => {
    const el = document.querySelector('aside')
    return el ? getComputedStyle(el).transitionDuration : 'none'
  })
  expect(Number.parseFloat(duration)).toBeLessThan(0.1)
})