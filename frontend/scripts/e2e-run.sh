#!/bin/sh
# Runs the Playwright E2E suite inside the compose network (compose service `e2e`).
# The browser, the Vite dev server (managed by Playwright), and the API all
# reach each other via container networking — no host-loopback involved.
set -e

# Bounded wait for the API to accept connections.
tries=0
until node -e "fetch('http://api:8000/health/live').then((r) => process.exit(r.ok ? 0 : 1)).catch(() => process.exit(1))"; do
  tries=$((tries + 1))
  if [ "$tries" -ge 30 ]; then
    echo "error: api not reachable at http://api:8000" >&2
    exit 1
  fi
  sleep 1
done

# Install dependencies on first run (cached in the frontend_node_modules volume).
if [ ! -e node_modules/.bin/playwright ]; then
  npm ci --no-audit --no-fund
fi

exec npx playwright test "$@"