import { defineConfig, devices } from '@playwright/test'

/**
 * E2E against the real dev stack:
 *   - API: `docker compose --profile dev up -d db api` (127.0.0.1:8000)
 *   - Vite dev server is managed by Playwright (webServer below) and proxies
 *     /api to the backend, so the browser only ever talks to localhost:5173.
 */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  retries: 0,
  timeout: 120_000,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'off',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:5173',
    reuseExistingServer: true,
    timeout: 60_000,
  },
})