# InventoryOS

Multi-tenant inventory SaaS for retail and wholesale businesses. Vendors register,
create an organization, configure their catalog and manage stock on a centrally
hosted PostgreSQL database.

## Stack

- **Backend**: Python 3.12+, FastAPI, Pydantic, SQLModel/SQLAlchemy 2 (sync sessions), psycopg 3, Alembic, pytest
- **Frontend**: React + TypeScript (strict) + Vite, Tailwind CSS v4, shadcn/ui, React Router, TanStack Query/Table, React Hook Form + Zod, Lucide, Recharts
- **Database**: PostgreSQL 18 via Docker Compose (isolated local instance, row-level security)

## Local setup

Requirements: Docker Desktop (WSL2), Python 3.12+ with `uv`, Node 20+.

```powershell
# 1. Environment
copy .env.example .env   # then fill secrets, or: python scripts/gen_env.py

# 2. One-time bootstrap
docker compose up -d db
docker compose ps                          # wait for healthy
python scripts/bootstrap_roles.py          # idempotent role bootstrap

# 3. build the backend image (needed after dependency changes)
$env:DOCKER_CONFIG="$PWD\.docker-config"; docker build -f backend/Dockerfile.tools -t inventoryos-backend backend
```

From here the dev stack is self-migrating: the `migrate` service applies
`alembic upgrade head` with the dedicated migration role before the API boots
(migrations can also be run manually: `docker compose run --rm -T backend
python -m alembic upgrade head`).

### Running the dev stack (recommended)

Everything runs in Docker Compose — API (uvicorn) and web (Vite dev server with
the `/api` proxy) talk over the compose network; your browser only needs the
published ports. Startup order is enforced by healthchecks:
db healthy → `migrate` (runs to completion) → api healthy → web.

```powershell
docker compose --profile dev up -d
docker compose --profile dev ps            # db healthy, migrate exited(0), api healthy, web up
```

- The same `up` also starts the one-shot `e2e` service (Playwright suite,
  ~2 min, then exits; run it ad hoc with
  `docker compose --profile dev run --rm -T e2e sh scripts/e2e-run.sh`)
- The API container runs as the unprivileged `app` user (uid 1000)
- Frontend: http://localhost:5173 (register/login, onboarding, app shell)
- Vite proxies `/api/*` to the `api` service, so cookies flow same-origin
- First `web` start runs `npm ci` inside the container (~1 min, cached in the
  `frontend_web_node_modules` volume)
- Stop the web/API servers: `docker compose --profile dev stop web api`
  (leave `db` running; never `down -v`)
- Safe restart that preserves all data: `docker compose --profile dev restart`

### Sample onboarding steps

1. Open http://localhost:5173 and register (password: 12+ chars with upper,
   lower and a digit).
2. Complete the onboarding wizard: name your organization, pick currency and
   timezone — the org is created and you become its owner.
3. Catalog: create a category, an attribute definition on it, a unit of
   measure, then a product with its first variant (SKU, prices) — optionally
   seed opening stock from the product form (posted as an adjustment).
4. Warehouses & stock: create a warehouse, post an adjustment or transfer.
5. Orders: create a purchase order (supplier), submit and receive it; create
   a sales order (customer), confirm and fulfill it.
6. Team: invite a member by email, share the dev invitation token shown in
   the team page (dev build only — production would email it), have them
   register and accept.
7. Data: dashboards, movement history, low-stock report, audit log and CSV
   import (Products → Import wizard) are all live immediately.

### Running tests

The backend tooling is containerized (Docker-internal network `db:5432`):

```powershell
# run the full backend suite against the real PostgreSQL 18 instance
docker compose run --rm -T backend python -m pytest tests

# lint (ruff — the repo's static gate; B008 is ignored: FastAPI Depends() idiom)
docker compose run --rm -T backend ruff check .

# frontend: lint, typecheck, build
cd frontend; npm run lint; npx tsc -b; npm run build

# e2e (Playwright, in-container; requires the api service)
docker compose --profile dev up -d db api
docker compose --profile dev run --rm -T e2e sh scripts/e2e-run.sh

# API request collection (Bruno CLI, 128 requests incl. error cases)
cd bruno; npx --yes @usebruno/cli run . -r --env dev
```

Tests create and drop a disposable `inventoryos_test` database on the real
PostgreSQL instance — never SQLite (RLS/JSONB/locking require real PostgreSQL),
never the dev database.

### Backups

```powershell
# dump (inside the db container — the dev volume is never touched)
docker compose exec -T db sh -c "pg_dump -U inventoryos_admin inventoryos -f /tmp/dev-backup.sql"

# restore into a scratch database to verify, then drop it
docker compose exec -T db sh -c "createdb -U inventoryos_admin inventoryos_restore && \
  psql -U inventoryos_admin -d inventoryos_restore -q -f /tmp/dev-backup.sql"
docker compose exec -T db sh -c "dropdb -U inventoryos_admin inventoryos_restore"
```

(Verified 2026-12-08: 1.4 MB dump, 10/10 key-table row counts identical after
restore; see docs/implementation-plan.md §7.5.)

## URLs

- Frontend dev server: http://localhost:5173
- Backend API: http://localhost:8000/api/v1
- OpenAPI docs: http://localhost:8000/docs (exported spec: docs/openapi.json)
- Health: http://localhost:8000/health/live, /health/ready

## DBeaver connection (local development)

| Setting | Value |
|---|---|
| Host | 127.0.0.1 |
| Port | 5434 |
| Database | inventoryos |
| Username | inventoryos_app (runtime, restricted) or inventoryos_admin (local admin) |
| Password | from your local `.env` (`APP_DB_PASSWORD` / `POSTGRES_PASSWORD`) |

## Database roles

| Role | Purpose |
|---|---|
| `inventoryos_admin` | Bootstrap superuser created by the postgres image (local dev only) |
| `inventoryos_migrate` | Migration owner: applies Alembic migrations, owns schema objects |
| `inventoryos_app` | Runtime: NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOBYPASSRLS; only DML granted via default privileges |

The application connects **only** as `inventoryos_app`. Migrations run only with
migration credentials. RLS is forced on all tenant-owned tables.

## Safety rules

- Never `docker compose down -v`, `docker system prune`, or remove other volumes.
- Never commit `.env` (gitignored). Secrets are generated with `python secrets`.
- Local Docker is a development environment, not a production deployment.

## Local security exceptions (dev only — fix before production)

- **Cookies over plain HTTP**: the refresh-token cookie is `Secure=False` in
  the local dev stack (no TLS); production must serve everything over HTTPS
  and set `Secure` (see settings `ENV=development` branches).
- **CSRF and cross-origin**: CORS is opened only to the Vite dev origin, and
  the CSRF double-submit cookie is validated on refresh/logout — over plain
  local HTTP these protections are as strong as the transport, i.e. not
  production-grade.
- **Email delivery is not wired**: invitation emails are **not sent** — the
  invitation token is returned in the API response and surfaced in the Team
  UI (dev builds only). Real email verification/delivery is a pre-production
  requirement (spec §4.3(10)).

## Deferred functionality (out of MVP scope — spec §1.4)

No placeholder or decorative UI exists for any of these:

1. Batch/expiry/serial tracking — single on-hand quantity per variant/warehouse.
2. Custom roles — exactly the six fixed roles.
3. Barcode scanning workflows — barcode is stored data only.
4. Stock reservations / backorder allocation.
5. Returns and refunds.
6. Billing, invoicing, payments.
7. External integrations (e-commerce/accounting) and AI features.
8. Multi-currency accounting and UoM conversions — one currency per org.
9. In-transit (multi-step) transfers — transfers are immediate and atomic.
10. Per-tenant database provisioning — one shared DB with RLS isolation.
11. Email infrastructure — token generation/verification only.
12. Platform-admin access to tenant business data — account status only.
13. Accounting-grade COGS — dashboard valuation is an estimate (labeled as such).

## Production deployment notes

**The local Docker stack is not a production deployment.** For production:

- Private, non-exposed database (no published port; VPC/private networking),
  with managed backups (PITR) and a restore drill.
- TLS everywhere (terminate at a load balancer); cookies `Secure` + `HttpOnly`.
- Email service wired for invitations and verification before launch.
- Secrets from a secret manager — never `.env` files; rotate `SECRET_KEY`
  via a controlled re-issue of access tokens.
- Migrations run as a release step with the migration role (as the `migrate`
  service demonstrates), never from the request path.
- Rate limits keyed on the client IP: behind a reverse proxy or load
  balancer, run uvicorn with `--proxy-headers` and
  `--forwarded-allow-ips=<proxy>` so limits apply per real client —
  otherwise every visitor shares the proxy's IP (review HIGH-1). Rate
  limits tuned to real traffic (the dev register ceiling of 200/h is a
  test-only override; production default is 20/h/IP).

## Docs

- [Implementation plan](docs/implementation-plan.md) — progress, decisions, blockers
- [ERD](docs/erd.md) — entity-relationship diagram (generated from the shipped schema)
- [API](docs/api.md) — API surface documentation (+ docs/openapi.json)
- Bruno collection ([bruno/](bruno/)) — runnable requests for every endpoint