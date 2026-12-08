#!/bin/sh
# Dev web server entrypoint (compose service `web`).
# Serves the frontend on 0.0.0.0:5173 (published as 127.0.0.1:5173) with the
# /api proxy targeting the api service over the compose network.
set -e

# Install dependencies on first run (cached in the frontend_web_node_modules volume).
if [ ! -e node_modules/.bin/vite ]; then
  npm ci --no-audit --no-fund
fi

exec npm run dev -- --host 0.0.0.0 --port 5173