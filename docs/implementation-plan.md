# Implementation Plan

Living document: completed tasks, next steps, decisions, blockers. Updated at the
end of every sub-task with exact commands and results (passed / failed / not run).

## Status: Phase 1 — Foundation (COMPLETE)

Phase 1 verification gate passed 2026-12-03. Evidence:

| Check | Command | Result |
|---|---|---|
| DB healthy | `docker compose ps` | `inventoryos-db Up (healthy)` |
| Migrations | `docker compose run --rm backend alembic upgrade head` + `current` | OK, `0001 (head)` |
| Backend tests | `docker compose run --rm backend python -m pytest tests` | **13 passed** (11 unit + 2 integration on real PostgreSQL) |
| Health | `gate_health.py` | live 200 `{"status":"ok"}`; ready 200 `{"status":"ok","db":"up"}` |
| Frontend | `npm run build` | OK (`tsc -b && vite build`, 3.66s) |

Live DB connectivity confirmed as `inventoryos_app` before continuing (AGENTS.md §10 step 1 exit criterion).

### Completed

- **1.1 Isolated PostgreSQL 18 via Docker Compose** (2026-12-03)
  - `compose.yaml`: project `inventoryos`, service `db`, `postgres:18`, database
    `inventoryos`, named volume `inventoryos_pgdata` mounted at
    `/var/lib/postgresql` (versioned data dir), `127.0.0.1:5434->5432`,
    `pg_isready` healthcheck.
  - `.env` generated via `python secrets` (`scripts/gen_env.py`); values never printed/committed.
  - Evidence: `docker compose ps` → `Up (healthy)`; `psql` →
    `inventoryos | inventoryos_admin | PostgreSQL 18.7`. Port 5434 was free.
    Unrelated container `noor-foods-db` untouched.
- **1.2 Bootstrap roles** (2026-12-03)
  - `backend/scripts/bootstrap_roles.sql` (idempotent template) + `scripts/bootstrap_roles.py`
    (renders from `.env`, pipes via stdin; no passwords in CLI args/source/logs).
  - `inventoryos_app`: LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS, 0 owned tables,
    USAGE-only on schema public. `inventoryos_migrate`: non-superuser owner role.
    Default privileges wired for migration-owner-created tables. PUBLIC revoked.
  - Evidence: script ran twice (idempotent, rc=0); `verify_roles.py` output recorded.
- **1.3 Backend scaffold** (2026-12-03)
  - uv + FastAPI modular monolith: `core/` + 9 modules (auth, organizations, catalog,
    inventory, purchasing, sales, analytics, imports, admin), each layered
    router/schemas/service/persistence. Sync SQLAlchemy 2 + psycopg 3.
  - Evidence: `uv sync` OK.
- **1.4 Typed settings** (2026-12-03)
  - `config.py` pydantic-settings: runtime vs migration URLs, SECRET_KEY >= 32 bytes,
    TTLs 900s/30d/7d, exact CORS origins, rate limits 10/min + 20/h, page sizes 20/100,
    import limits 5MB/5000 rows, body limit 2MB. Fail-fast on missing/placeholder secrets.
- **1.5 Alembic environment** (2026-12-03)
  - Dedicated migration config using migration credentials; single reversible chain
    (baseline `0001`). Evidence: `upgrade head` → `current` = 0001 → `downgrade base` →
    `upgrade head` all OK.
- **1.6 Health endpoints** (2026-12-03)
  - `/health/live` (no deps), `/health/ready` (SELECT 1 with 15s statement timeout → 503 degraded).
  - Evidence: live 200 `{"status":"ok"}`; ready 200 `{"status":"ok","db":"up"}` against the live DB.
- **1.7 Core machinery** (2026-12-03)
  - Unified error envelope `{error:{code,message,request_id,details}}` → 400/401/403/404/409/413/422/429/503;
    sanitized logging with request IDs; exact-origin CORS; pagination helper (default 20, max 100);
    decimal wire encoding (JSON strings ↔ Decimal, floats rejected).
  - Evidence: 11 unit tests pass (envelope, pagination clamping, decimal round-trip, no float drift).
- **1.8 Frontend scaffold** (2026-12-03)
  - Vite + React + TS strict + Tailwind v4 + shadcn/ui (button/card/input/label as real source),
    React Router, TanStack Query/Table, RHF + Zod, Lucide, Recharts. Layout
    `src/{components/ui,features,layouts,pages,hooks,lib,services,types}`.
  - Evidence: `npm run build` (tsc -b && vite build) OK.

### Environment notes / decisions

- **`uv run` is broken in this Windows git-bash** (exit 127); use `backend/.venv/Scripts/python.exe` directly on the host.
- **Host→DB network access is sandbox-restricted** (127.0.0.1:5434 blocked for spawned
  processes mid-session). Backend tests/alembic therefore run inside the `backend`
  Compose service (Docker-internal `db:5432`). Build the tools image with
  `DOCKER_CONFIG="$PWD/.docker-config" docker build -f backend/Dockerfile.tools -t inventoryos-backend backend`
  (the default `~/.docker/buildx` is sandbox-blocked).
- **shadcn CLI registry (ui.shadcn.com) is sandbox-blocked**; component sources are
  written manually (canonical new-york/Tailwind-v4 sources, MIT).
- Python 3.15.2 in the venv; container image `python:3.15-slim` matches.

## Status: Phase 2 — Tenancy & Auth (COMPLETE)

- **2.1 Identity/tenancy/audit migration** (2026-12-04): `0002_identity_tenancy_audit` —
  users, refresh_sessions, organizations, organization_members, organization_settings,
  invitations, audit_logs; helpers `current_tenant()` / `current_app_user()` (STABLE,
  fail-closed); RLS ENABLE+FORCE with USING+WITH CHECK on all 7 tables; 5 SECURITY DEFINER
  functions (pinned `search_path`); audit_logs append-only (UPDATE/DELETE revoked from the
  app role). Evidence: `scripts/verify_rls.py` → RLS-FAIL-CLOSED-OK; upgrade/downgrade reversible.
- **2.2 Security core** (2026-12-04): Argon2id, JWT HS256 (sub/type/exp/iat/jti), password
  policy (≥12 + upper/lower/digit), email normalization, refresh/CSRF tokens, cookie helpers,
  in-process fixed-window rate limiter. Evidence: 22 unit tests.
- **2.3 Auth module** (2026-12-04): register/login/refresh/logout/me — rotation,
  replay-revokes-family, CSRF double-submit + Origin check, rate limits, identical-401
  opacity. Two fixes landed with this task:
  1. Auth cookies set `Secure` unconditionally; cookie jars (httpx TestClient, browsers over
     plain HTTP) never send Secure cookies over http → refresh/logout always 401 in dev/test.
     Now `secure=settings.cookie_secure` (`env == "production"`); production keeps Secure.
  2. Replay family revocation was rolled back by the unit-of-work error path (401 → rollback).
     `service.refresh` now commits the revocation before raising.
  Evidence: `docker compose --profile tools run --rm -T backend python -m pytest tests -q`
  → **49 passed** (11 core + 22 security unit; 2 database + 14 auth integration).
- **Test-DB isolation fix** (2026-12-04): conftest used `setdefault("DB_NAME", ...)`, but the
  Compose backend service exports `DB_NAME=inventoryos` — in-container test runs silently
  treated the DEV database as the disposable test DB (drop/recreate/migrate/drop). conftest
  now forces `DB_NAME=inventoryos_test` unconditionally. Dev DB restored afterwards:
  `CREATE DATABASE inventoryos` + `scripts/bootstrap_roles.py` (idempotent) +
  `alembic upgrade head` → `0002 (head)`.

- **2.5 Organizations module** (2026-12-04): POST/GET/list/PATCH — atomic create via
  `app_create_organization` (slug omitted → derived with `-2..-99` de-confliction; explicit
  collision → 409), membership-gated reads (non-member → 404, never revealed), owner-only
  PATCH (`org.profile.write`), audited (created/updated). Two latent bugs found by the new
  tests and fixed:
  1. `write_audit` used `:metadata::jsonb` — SQLAlchemy's bind parser won't match a param
     followed by `::`, so the bind never rendered → psycopg syntax error. Now
     `CAST(:metadata AS jsonb)`.
  2. `app_accept_invitation` (migration 0002): `RETURNS TABLE (organization_id, role)` makes
     `organization_id` a PL/pgSQL variable → bare `WHERE organization_id = ...` ambiguous.
     Columns now table-qualified; dev schema rebuilt via `alembic downgrade base && upgrade head`.
  Evidence: full suite → **64 passed** (49 prior + 15 organizations integration tests:
  atomicity, slug collision/derivation, 404 non-member, non-owner PATCH 403 via seeded
  viewer membership, audit rows, 422 field details).

- **2.6 Team management & invitations** (2026-12-04): members list (paginated, `members.read`
  via new `app_list_members` SECURITY DEFINER fn — emails need it because `users` RLS hides
  other rows), role change + soft removal (owner only, last-active-owner → 409 with
  `FOR UPDATE` locking on owner rows), invitations (issue via `app_member_status` D11 check,
  7-day TTL, hashed single-use token, `EmailSender` port → `ConsoleEmailSender`, dev-only
  token in response), cancel, and `POST /invitations/accept` (top-level router; atomic
  accept via `app_accept_invitation`; invalid → 404, used/expired/active-membership → 409).
  Third PL/pgSQL ambiguity fix in `app_accept_invitation` (reactivation UPDATE WHERE);
  dev DB patched via one-off SQL (applied + removed), migration is source of truth.
  Evidence: full suite → **79 passed** (15 new team tests: lifecycle issue→accept→reuse 409,
  expiry 409, cancel, rate limit 429, D11 reactivate, removed-member 403, last-owner 409,
  role change effective next request, custom role 422, non-owner 403, pagination).

- **2.4 + 2.8 Tenant context & boundary gate (backend)** (2026-12-04): pipeline verified by
  `tests/integration/test_tenant_boundary.py` (9 tests): cross-tenant read 404/never-listed,
  cross-tenant write violates RLS WITH CHECK at runtime as `inventoryos_app`, no context leak
  across pooled connections (sequential requests as two tenants), membership removal effective
  immediately, missing/malformed context → 400 fail-closed, claimed-but-unbacked org → 403,
  suspended org → 403, no catalog endpoints exist yet.
  **Gate evidence (2026-12-04)**: backend suite
  `docker compose --profile tools run --rm -T backend python -m pytest tests -q` → **88 passed**
  (33 unit, 55 integration on real PostgreSQL, RLS enforced, NOBYPASSRLS); frontend
  `npm run build` → OK (2.22s). Remaining for Phase 2 completion: 2.7 minimal UI + Playwright.

- **2.7 Minimal real login/onboarding UI + Playwright** (2026-12-04):
  - `frontend/src/lib/api-client.ts`: single fetch wrapper attaching `Authorization`,
    `X-Organization-Id`, `X-CSRF-Token` (double-submit from the non-HttpOnly cookie); typed
    `ApiError` decoded from the envelope; single-flight 401 → refresh → retry once (module-level
    in-flight promise); session-end listeners reset the auth context; response bodies never
    coerce decimal strings (`DecimalString` type documented in `types/api.ts`); access token in
    memory only — only the organization ID is persisted (localStorage), never tokens.
  - Pages: landing, `/login`, `/register` (RHF + Zod, UX-level password-policy mirror,
    actionable error states incl. 429 rate-limit feedback, identical-401 generic message),
    `/onboarding` 2-step wizard (name/industry → currency/timezone; timezone list from
    `Intl.supportedValuesOf('timeZone')` with `'UTC'` always present — V8 omits it), app shell
    (collapsible sidebar, organization switcher setting `X-Organization-Id`, breadcrumbs via
    route `handle` + `useMatches`, shell renders only after identity + organization resolve;
    only implemented routes are linked). TanStack Query keys scoped per organization
    (`['organizations', orgId, 'profile']`). Router: `createBrowserRouter` (data router —
    `useMatches` requires it; declarative `<BrowserRouter>` crashed the shell).
  - **E2E runs containerized** (compose service `e2e`, image
    `mcr.microsoft.com/playwright:v1.65.2-noble`): browser + Vite dev server (Playwright
    webServer) + api all on the compose network. Reason: the sandbox blocks spawned processes
    from reaching host-loopback listeners (`ENETUNREACH`/`ERR_ADDRESS_UNREACHABLE` — hit for
    http-proxy, undici fetch, and the browser alike), so a host-run dev stack cannot work
    here; container-internal networking is unrestricted (same pattern as backend tests).
    `frontend/scripts/e2e-run.sh` waits for api health, `npm ci` on first run (cached in the
    `frontend_node_modules` volume), then `npx playwright test`. Run:
    `docker compose --profile dev run --rm -T e2e`.
  - Dev API service added (compose `api`, profile `dev`, `python -m uvicorn` on 0.0.0.0:8000,
    published 127.0.0.1:8000; `uvicorn>=0.34` added to backend deps, image rebuilt). Vite dev
    proxy is a custom undici-fetch middleware (`vite.config.ts` `devApiProxy`) targeting
    `VITE_DEV_API_TARGET` (http://api:8000 in-container) — preserves multi `Set-Cookie`;
    buffers bodies (dev only).
  - **Verify (2026-12-04)**: `docker compose --profile dev run --rm -T e2e` → **2 passed** —
    register → onboarding → shell renders with the authenticated identity + organization
    switcher (org details live from the API: slug/currency/timezone/industry, role `owner`);
    wrong-password login shows the generic "Invalid email or password." Final gates: backend
    suite → **88 passed** (26.49s, after image rebuild with uvicorn); `npm run build` → OK
    (8.60s).

### Next

- Phase 3 — Catalog: complete, see the Phase 3 section below.

### Blockers

- None current. (Sandbox network restrictions worked around via containerized tooling.)
- Note: `docker compose run` without `-T` can hang on this Windows git-bash when piped;
  always use `docker compose --profile tools run --rm -T backend ...` for test/script runs.
- E2E must run in-container (`docker compose --profile dev run --rm -T e2e`); host-run
  Playwright cannot reach the dev stack from this sandbox.
## Status: Phase 3 — Catalog (COMPLETE)

- **3.1 Catalog/parties/warehouses migration** (2026-12-04): `0003_catalog_parties_warehouses` —
  9 tables: categories (self-referencing composite FK, sibling-name uniqueness via
  `UNIQUE NULLS NOT DISTINCT (organization_id, parent_id, name)`), attribute_definitions,
  units_of_measure, products, product_variants (`UNIQUE(organization_id, sku)`,
  NUMERIC(18,4) prices ≥ 0), suppliers, customers, product_suppliers, warehouses
  (`UNIQUE(organization_id, code)`). Every parent carries `UNIQUE(organization_id, id)` so
  all child FKs are composite `(organization_id, ref)` — cross-tenant references are
  structurally impossible. RLS ENABLE+FORCE with fail-closed tenant policies on all 9.
  Evidence: `alembic upgrade`/`downgrade` reversible (REVERSIBLE-OK); dev DB at 0003;
  `scripts/verify_rls.py` extended to 16 tables → RLS-FAIL-CLOSED-OK.
- **3.2–3.5 Catalog module** (2026-12-04): `modules/catalog/` — schemas (StrictModel
  `extra="forbid"`, DecimalString prices, ≥1 variant on create), service (categories with
  sibling-uniqueness 409 + depth-capped cycle detection 422 + tree builder; attribute
  definitions with single_select option validation; units; products with atomic
  create + `_validate_attributes` across all four data types; variants with SKU 409 +
  last-active-variant archive 409; variant↔supplier links with cross-tenant 404;
  table-parameterized parties; warehouses), router (39 top-level routes per the design
  route table, permissions wired per the §2.1.2 matrix). `parties.write` split into
  `suppliers.write`/`customers.write` per design. All list endpoints: `q` search with LIKE
  escaping, status filters, D10 stable `(created_at, id)` sort. All mutations audited.
  Evidence: `tests/integration/test_catalog.py` (21 tests incl. composite-FK cross-tenant
  rejection at DB level as `inventoryos_app`, identical SKU in two orgs, exact decimal
  readback, 403 surface for all 6 roles, mass-assignment 422); full suite → **112 passed**.
- **3.6 Dev-only seed command** (2026-12-04): `scripts/seed_dev.py` — two fictional orgs
  (northwind-dev/contoso-dev, owners `owner@northwind-dev.test`/`owner@contoso-dev.test`,
  password `SeedPass1234`) with different category/attribute structures and deliberately
  overlapping SKU `SKU-001` + warehouse code `MAIN`; idempotent existence-checked inserts;
  ENV=development guard; explicit `main()`, never automatic. One fix during verification:
  RLS hid `users`/`organizations` rows from the app role's existence checks (second run
  raised `email_taken`) — user lookup now goes through SECURITY DEFINER
  `app_auth_lookup_user`, and `app.user_id` is set before the org slug lookup so the
  membership policy applies.
  Evidence: run 1 → SEED-OK {users: 2, organizations: 2, units: 2, warehouses: 2,
  categories: 4, attribute_definitions: 5, products: 4, variants: 4}; run 2 → all counts 0
  with identical org ids (idempotent); psql confirms `SKU-001` (Thinkpad X1 / Merino Crew)
  and `MAIN` in BOTH orgs — tenant-scoped uniqueness proven; `tests/integration/test_seed.py`
  (seed twice against the disposable test DB, assert zero second-run counts + per-org
  SKU-001/MAIN visibility); full suite → **113 passed**.
- **3.7 Catalog UI** (2026-12-04): full frontend catalog surface per design §2.1.4 —
  `src/lib/permissions.ts` (client mirror of the §2.1.2 matrix; server stays the enforcer),
  `src/lib/catalog-api.ts` (typed layer over all catalog routes; money stays DecimalString),
  shared primitives (DataTable TanStack v9 wrapper, Skeleton, Textarea, Toast, Confirm/Form
  dialogs, NoPermission, EmptyState, StatusBadge, PaginationFooter). Pages: products list
  (URL-carried q/category/status/page filters, PAGE_LIMIT 20), product create/edit (dynamic
  attribute fields from the category's active definitions via a stable definitionsRef
  resolver; variants useFieldArray ≥ 1; **no stock input** — opening stock belongs to a
  stock adjustment), product detail (variant edit/archive dialogs; last-active-variant 409
  surfaces via toast), categories (recursive tree + rename/move with cycle-safe parent
  selection excluding the subtree + archive; per-category attribute definitions incl.
  single_select superRefine; units of measure), warehouses, and suppliers/customers via one
  shared PartiesPage. All forms RHF+Zod (UX-level mirrors of the backend limits); TanStack
  Table v9 (`useTable`/`tableFeatures`); toasts + confirm dialogs; role-gated NoPermission
  states. Router: catalog routes under /app with breadcrumb handles; ToastProvider mounted
  in App; sidebar links (Products/Categories/Warehouses/Suppliers/Customers).
  One fix during verification: the long-running `api` container predated the catalog router
  (no --reload → 404 on /api/v1/products etc.) — `docker compose --profile dev restart api`
  re-imports the mounted code; catalog routes then return 401 as expected.
  Evidence: `npm run build` → OK (tsc -b && vite build, 2.63s);
  `docker compose --profile dev run --rm -T e2e` → **4 passed** (2 auth-smoke + 2 new tests
  in `e2e/catalog.spec.ts`: owner builds category → attribute definition → unit → product
  with variant end-to-end incl. the dynamic attribute field; viewer invited via the
  dev-token invitation API sees the read-only surface — empty states render, write controls
  absent, no-permission notices on all five pages).
- **Phase 3 gate (2026-12-04)**: backend suite
  `docker compose --profile tools run --rm -T backend python -m pytest tests -q` →
  **113 passed** (unit + integration on real PostgreSQL, RLS enforced, NOBYPASSRLS);
  frontend `npm run build` → OK; e2e → **4 passed**. **Phase 3 COMPLETE.**

### Next

- Phase 4 — Inventory (tasks.md §4), awaiting explicit instruction to proceed.

### Blockers

- None current. Same sandbox workarounds as Phase 2 (containerized tooling, `-T`,
  in-container e2e). Note: after backend code changes, restart the api service
  (`docker compose --profile dev restart api`) — it runs without --reload.
## Status: Phase 4 — Inventory (COMPLETE)

- **4.1 Inventory migration** (2026-12-04): `0004_inventory_engine` — 8 tables:
  inventory_levels (`UNIQUE(organization_id, variant_id, warehouse_id)`,
  NUMERIC(18,6) on_hand ≥ 0 CHECK), stock_movements (append-only ledger — INSERT
  granted, UPDATE/DELETE revoked from `inventoryos_app`), idempotency_keys
  (request fingerprint + response snapshot), stock_adjustments/stock_transfers +
  their line tables, reorder_rules. Composite `(organization_id, ref)` FKs
  throughout; RLS ENABLE+FORCE fail-closed on all 8.
  Evidence: `alembic upgrade`/`downgrade` reversible (REVERSIBLE-OK); dev DB at
  0004; `scripts/verify_rls.py` extended to 24 tables → RLS-FAIL-CLOSED-OK.
- **4.2 Stock primitive** (2026-12-04): `StockService.apply` — the single mutation
  path. Idempotency-key claim with request-fingerprint replay (same key + same
  body → 200 with the stored snapshot; same key + different body → 409), savepoint
  so a rejected line rolls back the claim, deadlock retry ≤ 2, `_StockMutator`
  locks all (variant, warehouse) pairs in sorted order (deadlock-free) with
  `SELECT … FOR UPDATE`, first-touch upsert, negative-balance CHECK →
  `insufficient_stock` 409 with `{available, requested}` detail. Movements append
  with type/signed quantity/reference; audit written per operation.
  Evidence: `tests/unit/test_stock_primitives.py` (8) — locking order, fingerprint,
  replay, balance math.
- **4.3–4.4 Inventory API** (2026-12-04): `modules/inventory/` — POST
  `/stock/adjustments` and `/stock/transfers` (multi-line, atomic, Idempotency-Key
  required; transfer validates source ≠ destination and moves both sides in one
  primitive call), GET `/inventory/levels` + `/inventory/movements` (filterable,
  D10 stable sort), reorder-rules CRUD (per variant+warehouse threshold).
  Permissions per the §2.1.2 matrix (`inventory.write` = owner +
  inventory_manager + warehouse_staff; reads = all members). All mutations audited.
  Evidence: `tests/integration/test_inventory.py` (19) — happy paths, replay 200,
  fingerprint 409, insufficient 409, cross-tenant 404, 403 surface, RLS.
- **4.5 Reconciliation script** (2026-12-04): `scripts/reconcile.py` — recomputes
  Σ movements per level and reports drift; read-only by design (UPDATE/DELETE on
  stock_movements are revoked, and the script proves it: attempts fail with
  `privilege denied` → OK). `tests/integration/test_reconciliation.py` (2).
  Evidence: pytest OK; dev-DB run → `privilege: UPDATE/DELETE denied -> OK`,
  `levels checked: 0`, RC=0.
- **4.6 Concurrency integration tests** (2026-12-04):
  `tests/integration/test_concurrency.py` (7) — real parallel DB transactions via
  TestClient's shared blocking portal (`portal.call` from worker threads; sync
  endpoints run in FastAPI's threadpool with separate sessions). Covers: serialized
  deductions (8×−1 from 10 → final 2.000000, 9 movements), oversubscription (10×−1
  from 5 → exactly 5×201 + 5×409, final 0.000000), first-touch upsert race (8×+1 →
  1 level row, 8.000000), opposite transfers (deadlock-free, balances 9/11),
  3-warehouse transfer mesh (SUM invariant, no negatives), same idempotency key
  raced by 6 threads (exactly one 201, one movement, one header), failed op leaves
  no audit row. One fix: inline SQL `organization_id = (SELECT set_config(...))`
  fails (`operator does not exist: uuid = text`) — set_config returns text, so the
  tenant context is set via a separate execute before the query.
  Evidence: 4 consecutive full runs → RC=0 each (deterministic under FOR UPDATE
  serialization, not flaky).
- **4.7 Inventory UI + e2e** (2026-12-04): frontend inventory surface per design —
  `inventory-api.ts` (typed layer; Idempotency-Key header per confirmed
  submission, fresh `crypto.randomUUID()` — safe because failed ops record
  nothing), `inventory-utils.ts` (formatQuantity trims trailing zeros without
  Number coercion; compareQuantities fixed-scale 6dp string compare; isLowStock
  per D5 inclusive threshold), pages: balances (`/app/inventory`; warehouse/
  product/low-stock filters, unit-aware cells, low-stock badge, write-gated
  actions), movement history (`/app/inventory/movements`; type/warehouse/date
  filters, to-date extended to end-of-day, append-only note), multi-line
  adjustment and transfer forms (RHF+Zod + useFieldArray, product→variant
  dependent selects, review→ConfirmDialog with per-line SKU summary and in-dialog
  FormError so a rejected op stays visible; adjustment prefills from
  `?product=&variant=`), "Adjust stock" per active variant row on the product
  detail page (gated by `canWriteStock`, navigates with prefill), Inventory nav
  item + routes with breadcrumb handles. Two fixes during verification: (1)
  native selects clamp a prefilled value to "" while picker options load —
  product/variant selects are now controlled (`value` + `setValue`) so the
  prefill survives late options; (2) movements Reference column repeats the type
  word, so the e2e asserts ordered rows instead of bare cells.
  Evidence: `npx tsc -b` → OK; `npm run build` → OK;
  `docker compose --profile dev run --rm -T e2e` → **5 passed** (new
  `e2e/inventory.spec.ts`: API-dance setup then UI opening balance from the
  product page → transfer MAIN→DEPOT → history rows in occurred order →
  overdraft rejected with `6.000000 available` in the dialog, balances
  unchanged).
- **Phase 4 gate (2026-12-04)**: backend suite
  `docker compose --profile tools run --rm -T backend python -m pytest tests -q` →
  **149 passed** (unit + integration on real PostgreSQL, RLS enforced,
  NOBYPASSRLS); frontend `npm run build` → OK; e2e → **5 passed**; no line > 120
  chars in touched files. **Phase 4 COMPLETE.**

### Next

- Phase 5 — Orders (tasks.md §5), awaiting explicit instruction to proceed.

### Blockers

- None current. Same sandbox workarounds as Phase 2 (containerized tooling, `-T`,
  in-container e2e). After backend code changes, restart the api service
  (`docker compose --profile dev restart api`) — it runs without --reload.## Status: Phase 5 — Orders (COMPLETE)

- **5.1 Purchasing schema + PO lifecycle** (2026-12-07): `0005_orders` — 8
  order tables: purchase_orders (status check, currency), purchase_order_items
  (`UNIQUE(organization_id, order_id, variant_id)`, ordered > 0, unit_cost ≥ 0
  snapshot, `received_quantity BETWEEN 0 AND ordered_quantity` CHECK backstop),
  goods_receipts + items (qty > 0, composite FKs to PO and warehouse);
  sales_orders, sales_order_items (price snapshot, fulfilled bounds CHECK),
  fulfillments + items — RLS ENABLE+FORCE fail-closed on all.
  `scripts/verify_rls.py` extended to 32 tables → RLS-FAIL-CLOSED-OK.
  `modules/purchasing/`: POST/GET `/purchase-orders` (create → draft, NO stock
  change, unit-cost snapshots per line), GET `/purchase-orders/{id}`
  (ordered/received/outstanding per line), POST `.../submit` (draft →
  submitted), POST `.../cancel` (draft|submitted → cancelled; receipt
  existence checked BEFORE status so a received order → 409 `receipt_exists`),
  per design §2.1.3.3 — audited.
- **5.2 Goods receipt posting** (2026-12-07): POST `/purchase-orders/{id}/receive`
  [Idempotency-Key required; receive.post = owner/inventory_manager/
  warehouse_staff/purchasing_staff]: status ∈ {submitted, partially_received}
  else 409 `invalid_state`; every line 0 < qty ≤ outstanding else 409
  `over_receipt` with `{outstanding, requested}` detail; active tenant-owned
  warehouse; one ACID transaction posts positive movements via
  `StockService.apply` (scope "receipt"), increments per-line
  `received_quantity`, advances status — audited `receipt.posted`; replay → 200
  with the stored snapshot.
- **5.3 Sales schema, lifecycle, fulfillment** (2026-12-07): `modules/sales/`:
  POST/GET `/sales-orders` (draft, NO stock change, unit-price snapshots),
  GET `/sales-orders/{id}`, POST `.../confirm` (draft → confirmed),
  POST `.../cancel` (draft|confirmed → cancelled; fulfillment existence first →
  409 `fulfillment_exists`), POST `.../fulfill` [Idempotency-Key required;
  fulfill.post = owner/inventory_manager/warehouse_staff/sales_staff]:
  confirmed/partially_fulfilled only; over-ship → 409 `over_ship` with
  outstanding detail; insufficient stock rejects the whole fulfillment
  (available detail, no partial deduction); one transaction: negative
  movements + `fulfilled_quantity` increments + status advance — audited.
- **5.4 Audit trail read endpoint** (2026-12-07): GET `/audit-logs`
  [audit.read: owner, inventory_manager] — paginated (limit ≤ 100), filters
  actorId/action/entityType/entityId/from/to, ordered `created_at, id` ASC,
  sanitized metadata, GET-only (append-only, spec §5.12.1(3)). Actor emails
  resolved via `LEFT JOIN app_list_members(:oid)` (SECURITY DEFINER) — RLS on
  `users` hides other members from the app role. Registered in
  `TOP_LEVEL_ROUTERS` (paths confirmed via OpenAPI introspection: 57 paths).
- **5.5 Order tests + orders UI** (2026-12-07): integration tests
  `test_purchasing.py` (18), `test_sales.py` (19), `test_audit_read.py` (5) —
  lifecycle transitions, 409s, cumulative CHECK bounds, idempotent replay,
  cross-tenant 404, RLS, audit coverage. Frontend: order types in
  `types/api.ts`; `permissions.ts` po.write/so.write/receive/fulfill gates;
  `orders-api.ts` (fresh Idempotency-Key per receive/fulfill submission); six
  pages — PO list/detail/create and SO list/detail/create (supplier/customer
  pickers, product→variant lines with cost/price snapshot prefill,
  submit/cancel/confirm actions behind ConfirmDialogs, receive/fulfill flows
  with warehouse select + partial quantities + outstanding display, semantic
  status colors in `StatusBadge`, `describeApiError` extended to surface
  `outstanding` for over_receipt/over_ship; no optimistic updates —
  invalidate+refetch after every mutation); routes + nav items (Purchase
  orders / Sales orders).
  Evidence: `npx tsc -b` → OK; `npm run build` → OK; e2e `orders.spec.ts` →
  both pass: PO create → submit → partial receive → stock `4 pcs` +
  outstanding 6 → over-receipt rejected with `outstanding 6.000000`, balances
  unchanged; SO create (price prefilled `20.0000` snapshot) → confirm →
  partial fulfill → stock `1 pcs` → insufficient stock rejected with
  `1.000000 available`, nothing deducted.
- **Phase 5 gate (2026-12-07)**: backend suite
  `docker compose --profile tools run --rm -T backend python -m pytest tests -q` →
  **191 passed** (unit + integration on real PostgreSQL, RLS enforced,
  NOBYPASSRLS); frontend `npm run build` → OK; e2e → **7 passed**
  (auth-smoke 2, catalog 2, inventory 1, orders 2). **Phase 5 COMPLETE.**

### Next

- Phase 6 — Dashboard & analytics, CSV import, platform admin, team/settings/
  audit pages (tasks.md §6) — proceeding per explicit user instruction
  ("continue to all phases").

### Blockers

- None current. Same sandbox workarounds as Phase 2 (containerized tooling, `-T`,
  in-container e2e). After backend code changes, restart the api service
  (`docker compose --profile dev restart api`) — it runs without --reload.
## Status: Phase 6 — Dashboard, Import & Admin (IN PROGRESS)

- **6.1 Analytics backend** (2026-12-07): `modules/analytics/` rewritten from
  the Phase 1 stubs — `GET /dashboard/summary` (top-level `dashboard_router`),
  `GET /analytics/stock-movements`, `GET /analytics/low-stock` (delegates to
  inventory `list_levels` with low_stock=True). Summary semantics: org-wide
  `total_active_skus` (NOT warehouse-filtered), unit-safe `on_hand_by_unit`,
  estimated stock value from current cost_price (labeled an estimate, spec
  §5.10.1(3)), low stock requires a reorder rule (D5), out = on_hand 0, daily
  zero-filled UTC trend via generate_series (default 14 days, span > 366 →
  422), latest-10 recent movements (own query — inventory `list_movements`
  sorts ASC), per-warehouse breakdown; `?from`/`?to`/`?warehouseId` filters;
  naive datetimes normalized to UTC. SQL discovery: SQLAlchemy `text()` does
  NOT bind `:param::date` (silently skipped → Postgres syntax error at ":");
  `CAST(:param AS date)` is required. Tests `test_analytics.py` (10): empty
  org zeroed, tenant isolation with identical SKU, mixed units, low/out
  counts, trend+recent, warehouse filter, shared-URL reproduction (owner vs
  viewer identical JSON), malformed range/granularity 422, permission surface,
  naive datetimes.
  Evidence: analytics file 10/10; full backend suite **201 passed** RC=0;
  line-length + `py_compile` clean; dev api restarted — all three endpoints
  return 401 unauthenticated (live).
- **6.2 Dashboard UI** (2026-12-07): `pages/dashboard.tsx` replaces AppHome
  at the `/app` index route (org profile content moves to Settings in 6.6;
  AppHome deleted). Metric cards (Active SKUs / unit-safe On hand / Estimated
  value with "not accounting-grade COGS" hint / Stock alerts low·out),
  Recharts AreaChart trend (inbound `--chart-2`, outbound `--chart-5`,
  `isAnimationActive=false`, `role="img"` + aria-label) and BarChart warehouse
  breakdown (`--chart-1`) with detail table, latest-10 movements table (rose
  negative / emerald positive). Filters URL-carried via `useSearchParams`
  (spec §5.10.1(5)): presets 7/14/30 days write explicit ISO `from`/`to`,
  warehouse select writes `warehouseId` — defaults intentionally NOT written
  back so post-login `toHaveURL(/\/app$/)` assertions hold; absent params =
  backend default window. `Number()` for chart geometry only; displayed values
  stay DecimalString. Empty states: "No data yet" (0 active SKUs), "No
  movements in this window", "No warehouses yet". New `analytics-api.ts` +
  analytics types in `types/api.ts`.
  Fixes surfaced by the e2e run: (1) `use-auth` now seeds the
  active-organization store on every membership load (login / register /
  bootstrap / reload) and clears it on session end — previously the store was
  only persisted by a shell effect that runs AFTER index-route queries fire,
  so the dashboard's first request missed the X-Organization-Id header (422);
  AppHome masked this because its org-profile endpoint is membership-scoped,
  not tenant-scoped. (2) dev api `REGISTER_RATE_LIMIT_PER_HOUR=200` (compose
  dev service only, production default untouched) — the suite's per-run
  registrations exceeded the 20/hour in-process limiter (429 in api logs).
  (3) `inventory.spec.ts` no longer asserts transfer_out before transfer_in:
  both movements share one transaction timestamp and the `occurred_at, id`
  UUID tiebreak is random (spec §5.7.1(5) mandates ordering by occurrence
  only) — a pre-existing 50% flake; now asserts row count 4 + adjustment first
  + both transfer types present. (4) `auth-smoke.spec.ts` asserts the
  Dashboard heading instead of the removed org-name heading.
  Evidence: `npx tsc -b` → OK; `npm run build` → OK; e2e → **8 passed**
  (auth-smoke 2, catalog 2, inventory 1, orders 2, dashboard 1 — owner sees
  `1` active SKU / `5 pcs` / `USD 50` / `0 low · 0 out`, both adjustments in
  recent movements, trend chart visible, preset + warehouse clicks write
  from/to/warehouseId to the URL, and an invited viewer reproduces the
  captured URL in a fresh session with identical metrics).

- **6.3 CSV import backend** (2026-12-07): migration `0006_import_jobs.py`
  (import_jobs: status validating|rejected|validated|committed|failed, counts +
  validation_results + rows_data JSONB, UNIQUE(organization_id, id), RLS
  ENABLE+FORCE + policy, downgrade). `modules/imports/` placeholders replaced —
  POST `/imports/products/preview` (201; async chunked read capped at
  `max_import_bytes`, 1 MiB chunks), POST `/imports/products/commit` (200),
  GET `/imports` (Page, newest first), GET `/imports/{job_id}` (detail with
  validation_results); all `_ctx("imports.run")` (owner + inventory_manager).
  Preview gates in order: `.csv` extension → 422 unsupported_file_type; bytes >
  5 MB → 413 file_too_large (limit stated); executable magic (MZ/ELF/shebang/NUL)
  → 422; utf-8-sig decode + csv strict → 422; header must contain sku,
  product_name, category_path, unit_code, cost_price, sale_price (unknown or
  attr:* columns rejected) → 422 invalid_header; > 5000 rows → 422 (limit
  stated). Rejected jobs persist (explicit commit before raise) and stay
  queryable. Per-row validation: spreadsheet-style row numbers (header = 1),
  required/length caps, in-file duplicate SKU, Decimal prices (≥ 0, < 10^14),
  category_path exact "A > B" resolution, unit code, existing SKU → update with
  category_mismatch check (imports never move products), new SKU → create with
  category_archived check; `attr:<key>` columns coerced (number → int/float,
  boolean, single_select exact option) and validated against category
  definitions (unknown / missing required / type); empty cell keeps the
  existing value (update merge over current attributes). rows_data stores only
  preview-valid rows. Commit re-validates each row inside a SAVEPOINT
  (begin_nested): create-but-SKU-now-exists → failed sku_already_exists (D3 —
  never silently converted to update), update-but-gone → sku_not_found,
  category/unit re-checks; applies via its own INSERT/UPDATE SQL (catalog
  service not reused — its _unique_conflict rolls back the whole session);
  COALESCE keeps empty optional cells; single `import.committed` audit row;
  outer exception → full rollback, tenant context re-established, job marked
  failed. `core/csv_safety.py::sanitize_csv_cell` — formula-injection
  sanitizer (leading =+-@\t\r → prefixed ') as the reusable primitive spec
  §4.3(7) requires every future export path to route through (MVP ships no
  export endpoint; unit-tested now).
  Test fixes during verification: conftest fixture is `api_client` (file used
  `client` — 11 setup errors); test_update_semantics used the same SKU on two
  rows so the (correct) in-file duplicate check fired before category_mismatch
  — rewritten with a second product.
  Evidence: `py_compile` + line-length clean (7 files); unit
  `test_csv_safety.py` → **14 passed** RC=0; integration `test_imports.py` →
  **11 passed** RC=0 (preview mutates nothing, mixed-file commit counts
  {created 1, updated 1, skipped 2, failed 0} + audit, D3 race → failed, stale
  409 / unknown 404, file gates incl. 413 + 6 rejected jobs, typed attrs,
  update semantics, category paths, permissions, tenant isolation, list
  order); full backend suite → **226 passed** RC=0 (104.45s); dev DB
  `alembic upgrade head` → `0006 (head)`; api restarted — all four endpoints
  return 401 unauthenticated (live).

- **6.4 Import wizard UI** (2026-12-07): `pages/imports.tsx` — upload step
  (client-side .csv/5 MB pre-checks; the server remains the enforcer), per-row
  preview table (spreadsheet row numbers, valid/invalid badges, create/update
  action, per-row reasons), commit confirmation ("Apply import" ConfirmDialog),
  result banner (created · updated · skipped · failed), and a paginated job
  history with Open links. The selected job is URL-carried (`?job=`) so a
  pending import is addressable across tabs — a stale tab that commits after
  another tab surfaces the server's 409 import_stale and converges to the
  job's true state (the error message survives the refetch). Role gating:
  `canRunImports` (owner + inventory_manager) — the sidebar item is
  role-filtered and the page renders the NoPermission state; the server
  enforces `imports.run` regardless. Supporting changes: `apiUpload` multipart
  helper in api-client (browser sets the boundary; auth/org/CSRF headers
  mirror apiFetch), `lib/imports-api.ts`, import types in `types/api.ts`,
  StatusBadge extended with the import lifecycle hues, App route
  `/app/imports`, and the stale "Analytics arrives in a later phase." sidebar
  note removed (false since 6.1).
  Fixes surfaced by the e2e run: (1) the history list did not refresh after
  upload (stale cache) — upload success now invalidates the import-jobs
  queries; (2) commit errors were only visible while the job still looked
  validated — the FormError moved outside the status blocks and commit errors
  now invalidate so the view converges to the server's truth.
  Evidence: `npx tsc -b` → OK; `npm run build` → OK (3.37s); e2e
  `imports.spec.ts` → **1 passed** (client .txt pre-check, preview row
  numbers + reasons, second-tab commit counts 1 created/0 updated/1 skipped/
  0 failed, valid product API-verified, stale-tab re-commit → "import job is
  not awaiting commit" surfaced, viewer: no Import nav item +
  no-permission state); full e2e suite → **9 passed** (47.7s, no regressions).

- **6.5 Platform administration backend** (2026-12-07): migration
  `0007_platform_admin.py` — three SECURITY DEFINER functions owned by the
  migration role with pinned `search_path` (G12):
  `app_admin_list_organizations` (member_count = active members, stable
  (created_at, id) sort, ?status filter), `app_admin_count_organizations`,
  and `app_admin_set_organization_status` (404 organization_not_found P0002 ·
  409 invalid_state P0003 · target-status whitelist · audit row written
  inside the function — the runtime role has no tenant context on admin
  paths, so audit_logs RLS would reject a service-level append; platform
  marker `{"platform": true, "from", "to"}` per design §2.2.2.11). Every
  function re-checks the caller's is_platform_admin flag from the session
  user (fail closed) — the API dependency is defense in front, not the gate;
  migration credentials are never used by the API. EXECUTE granted only to
  inventoryos_app and revoked from PUBLIC. `core/tenant_context.py::
  require_platform_admin` — separate explicit authorization (user-scoped
  flag; tenant-role credentials always 403). `modules/admin`: GET
  /admin/organizations (?status validated → 422, paginated
  Page<AdminOrganizationView>), POST .../suspend, POST .../reactivate;
  DBAPIError string-mapped to typed errors like the organizations service.
  The pre-existing tenant-context 403 ("organization is suspended") blocks
  all member access while every row is preserved.
  Test fix during verification: the audit test originally read the trail
  while the org was suspended — correctly 403 (suspend blocks all member
  access); rewritten to assert that block, then read both transitions after
  reactivation.
  Evidence: py_compile + line-length clean (6 files); integration
  `test_admin.py` → **8 passed** RC=0 (401s; owner 403 incl. with org
  header; list pagination envelope + member_count + ?status filter + 422
  bogus; suspend → member 403 "organization is suspended" + row preserved +
  reactivate restores; 409 double suspend/reactivate; 404 unknown; audit
  org.status_changed platform marker visible to the owner, actor_email None;
  platform admin denied on tenant endpoints, org detail 404, membership list
  empty); full backend suite → **234 passed** RC=0 (104.74s); dev DB
  `alembic upgrade head` → `0007 (head)`; api restarted — live: GET/suspend/
  reactivate → 401 unauthenticated, 403 "platform admin access required"
  with a non-admin token.

- **6.6 Team/settings/audit/admin pages + e2e** (2026-12-07): frontend pages
  `pages/team.tsx` (member list with role comboboxes, invite dialog, pending
  invitation table with copy-link + revoke, remove-member ConfirmDialog),
  `pages/settings.tsx` (org profile form + profile form; onSaved reloads
  memberships), `pages/audit.tsx` (paginated trail, actor display "Platform
  admin" when metadata.platform), `pages/admin.tsx` (org table with
  member_count, suspend/reactivate ConfirmDialogs). Supporting: types
  (Member, Invitation, AuditLogEntry, AdminOrganization), `lib/permissions.ts`
  (canManageTeam/canWriteOrgProfile/canReadAudit), `lib/team-api.ts`,
  `lib/admin-api.ts`, StatusBadge pending/used/expired/removed/suspended
  hues, App routes (/app/team, /app/settings, /app/audit, /app/admin) with
  crumbs, app-shell nav items (Audit log owner+inventory_manager; Platform
  admin platformAdminOnly) + role filter, settings onSaved widened to
  `() => Promise<unknown>`. `e2e/team.spec.ts`: invite via UI dialog (dev
  token captured via waitForResponse on the UI's own POST — the list
  endpoint returns token: None), invitee register + accept via API, member
  appears with role, inline role change effective on the next request
  (/auth/me API check), last-owner removal blocked (409 → alert toast),
  invitation flips to used.
  **Bug found by the full-suite run and root-caused**: intermittent 401
  "invalid credentials" on freshly registered users, 403 on fresh
  memberships, and one stale refetch. Log forensics + a hammer repro
  (sequential register→org-create on a pooled connection failed within
  8–27 iterations; same token probed 200 immediately after) proved the API
  answered follow-up reads while the previous request's commit was still
  in flight: FastAPI closes dependency-with-yield exit stacks only AFTER
  the response is delivered (routing.py: `await response(...)` inside the
  request_stack `async with`), so `get_db_session`'s teardown commit raced
  the client's next request — a read-your-writes violation across requests.
  Fix: `core/db_commit.py` DBCommitMiddleware — `get_db_session` registers
  its session on `request.state`; the middleware commits it (via
  run_in_threadpool) before forwarding `http.response.start` on success
  responses (status < 400; error paths still roll back in the teardown,
  which stays as a no-op safety net guarded by `session.in_transaction()`).
  Temporary diagnostics (hammer scripts, COMMIT-START/DONE + AUTH-MISS
  logging) removed after verification.
  Evidence: `npx tsc -b` → OK; `npm run build` → OK (3.63s); single e2e
  `team.spec.ts` → **1 passed** (20.5s); hammer repro → **40/40 ok** (was
  failing ≤27); backend suite after the middleware → **234 passed** RC=0
  (180.43s); full e2e suite → **10 passed** (1.7m, incl. team.spec 8.5s —
  previously 9 passed/1 failed and 8 passed/2 failed on the unfixed API).

- **6.7 Responsive/a11y polish + e2e** (2026-12-08): survey found the dark
  tokens existed but `.dark` was never applied, light `--muted-foreground`
  (0.556 ≈ 3.5:1) and `--destructive` (≈ 3.8:1) failed AA, the sidebar was
  `hidden sm:flex` (no navigation at all below 640px), no skip link, and the
  hand-rolled dialogs had no focus trap/restore. Implemented: `index.html`
  (title InventoryOS + pre-paint theme script: localStorage →
  prefers-color-scheme → `.dark`), `hooks/use-theme.ts` (NEW: follows system
  until an explicit persisted choice), `lib/focus-trap.ts` (NEW: trapTab),
  `index.css` (AA tokens: muted-foreground → oklch(0.45 0 0), destructive →
  oklch(0.505 0.19 27.3), ring → oklch(0.556 0 0); base-layer `:focus-visible`
  outline rule; `prefers-reduced-motion` block at 0.01ms), `ui/dialog.tsx`
  (useModalFocus: focus card on open, Tab trapped, Escape closes, focus
  restored to the trigger), `layouts/app-shell.tsx` (mobile drawer:
  role=dialog + aria-modal + backdrop + Escape + Tab trap + focus restore to
  the hamburger, aria-expanded/controls; theme toggle Sun/Moon; skip link;
  nav aria-label; `main id="main-content"` tabIndex -1; p-4 sm:p-6),
  `ui/button.tsx` (destructive `text-white` → `text-background`, dropped the
  20%-opacity focus-ring override). `e2e/responsive.spec.ts` (NEW): mobile
  375×667 drawer open/navigate/close + no horizontal overflow on /app,
  /app/products, /app/team + theme toggle both ways; desktop sidebar; keyboard
  skip link → main landmark → visible focus indicator; reduced-motion
  transition duration < 0.1.
  Two defects found during verification and fixed: (1) spec race —
  `waitForLoadState('networkidle')` fires while the page still shows
  FullPageLoading (auth bootstrap pending; a debug dump showed 0 focusable
  elements), so the keyboard test's Tab hit nothing — replaced with explicit
  shell waits (`#main-content` / nav visible); (2) dark-mode destructive
  button: white on oklch(0.704 0.191 22.216) = 2.89:1 fails AA →
  `text-background` (near-black on the same red = 6.84:1).
  Accessibility checklist (recorded per tasks.md §6.7 verify):
  - Keyboard: skip link is the first Tab stop, Enter focuses #main-content;
    dialogs and the mobile drawer trap Tab, close on Escape, and restore
    focus to the trigger; interactive elements show `:focus-visible`
    indicators (2px outline or 3px ring) — all e2e-verified.
  - Contrast (computed oklch→sRGB→WCAG, all ≥ AA): light fg/bg 19.79,
    muted-fg 7.44, destructive text 6.48, ring (non-text ≥ 3) 4.73,
    destructive button text 6.48, primary button 17.16; dark fg/bg 18.96,
    muted-fg 7.63, destructive text 6.84, ring 4.18, destructive button text
    6.84, primary button 14.22.
  - Focus/motion: global focus-visible rule; reduced-motion collapses all
    animations/transitions to 0.01ms (e2e-asserted).
  - Responsive: 375px drawer navigation + zero horizontal overflow on the
    spot-checked pages; ≥640px persistent sidebar, no hamburger.
  Evidence: `npx tsc -b` → OK; `npm run build` → OK; responsive spec solo →
  **4 passed** (32.0s); full e2e → **14 passed** (2.6m). One intermediate
  full-suite run failed 3 old specs under transient host slowness (API logs
  showed 201/200 for the exact timed-out flows; identical code re-ran 14/14
  with the wrong-password test 1.3m → 15.7s) — environmental, not a
  regression; throwaway contrast + debug scripts deleted after use.

- **7.1 Permission/isolation review** (2026-12-08): survey of the endpoint
  surface + ROLE_PERMISSIONS (core/permissions.py) confirmed every write
  endpoint is gated by `require_permission` (core/tenant_context.py:93),
  which FastAPI solves before body validation, so denied roles get 403
  regardless of payload validity. **Mass-assignment audit**: grep across all
  `modules/*/schemas.py` request models — no request schema accepts
  `organization_id` (only response models do); `role` appears only in
  `UpdateMemberRequest`/`InvitationCreateRequest` (team endpoints, by design,
  ROLE_PATTERN-validated). **New systematic matrix test**
  `backend/tests/integration/test_permission_matrix.py` (16 tests): one org
  with owner + one member per role (invite→register→accept), prerequisite
  data as owner (category/unit/product+variant/2 warehouses/supplier/customer,
  1000-unit opening adjustment), one submitted PO per receive-permitted role
  and one confirmed SO per fulfill-permitted role; then every operation class
  × every role asserting the exact status from ROLE_PERMISSIONS — catalog.write
  /warehouses.write (owner+im), suppliers.write (+purchasing), customers.write
  (+sales), stock.adjust/stock.transfer (+warehouse), po.write (+purchasing),
  receive.post (+warehouse+purchasing), so.write (+sales), fulfill.post
  (+warehouse+sales), imports.run (owner+im), audit.read (owner+im, 200),
  team.write + org.profile.write (owner only — im also 403), and all 11 read
  endpoints (levels/movements/dashboard/members included) 200 for every role.
  Unique `Idempotency-Key` per stock-mutating attempt (adjustments/transfers
  require it; receive/fulfill replay-safe). **AGENTS.md §11 isolation list**
  re-verified as already automated: cross-tenant read 404 / write RLS / pooled
  context reset / membership replacement / missing+malformed context 400 /
  non-member context 403 / suspended org 403 (test_tenant_boundary.py),
  overlapping SKUs across tenants (test_analytics.py, test_seed.py),
  cross-tenant FK (test_catalog.py:342), refresh replay revocation + CSRF
  (test_auth.py), last-owner guard (test_team.py:192), platform-admin gating
  (test_admin.py). **Reconciliation in CI**: test_reconciliation.py invokes
  scripts/reconcile.py (passes after stock ops; detects a deliberately
  diverged balance, then repairs).
  Evidence: `docker compose --profile tools run --rm -T backend python -m
  pytest tests/integration/test_permission_matrix.py` → **16 passed**
  (25.91s); full suite `... python -m pytest` → **250 passed** (305.05s,
  was 234); dev-DB reconciliation `... backend python scripts/reconcile.py`
  → privilege UPDATE/DELETE on stock_movements denied, 59 levels checked,
  "movement sums equal balances; stock_movements append-only", **exit 0**.

- **7.2 Playwright E2E suite** (2026-12-08): coverage survey against tasks.md
  §7.2 found two gaps — tenant switching between two organizations and the
  warehouse_staff surface (viewer read-only was already covered). Two new
  specs: `e2e/tenant-switch.spec.ts` (one user owns two orgs; the SAME SKU is
  created independently in both tenants — overlapping SKUs, AGENTS.md §11;
  the organization switcher swaps the active tenant, products refetch scoped
  to it alone, switch back keeps data intact) and `e2e/roles.spec.ts`
  (warehouse_staff: Inventory/Purchase orders/Sales orders nav present,
  Import/Team/Settings/Audit log absent; New adjustment + New transfer
  available; suppliers show the no-permission notice with no create card;
  New purchase order / New sales order absent).
  **Real defect found by the new tenant-switch spec and fixed**: the first
  refetch after an organization switch queried the PREVIOUS tenant — the
  api-client reads X-Organization-Id from localStorage per request
  (api-client.ts:165), but the shell persisted the new org id in a parent
  `useEffect`, which runs AFTER child page query effects (React runs child
  effects first), so the post-switch fetch went out with the old tenant's
  header and cached the old tenant's data under the new org's query key —
  a cross-tenant data leak in the UI (the backend itself was never at fault;
  use-auth's `ensureActiveOrganization` had already anticipated the same
  race for the bootstrap path). Fix in `layouts/app-shell.tsx`:
  `selectOrganization` persists to localStorage synchronously BEFORE the
  state update (used by both the desktop and mobile switchers), and the
  membership-invalidation fallback persists its resolved id too.
  Evidence: `npx tsc -b` → OK; `npm run build` → OK (9.18s); new specs solo
  (`docker compose --profile dev run --rm -T e2e sh scripts/e2e-run.sh
  e2e/tenant-switch.spec.ts e2e/roles.spec.ts`) → roles passed, tenant-switch
  failed pre-fix (Playwright error-context snapshot showed Beta selected but
  Alpha's product + category tree rendered), passed post-fix (12.6s); full
  suite `docker compose --profile dev run --rm -T e2e` → **16 passed**
  (2.3m) — signup→onboarding→catalog, PO receive, SO fulfill, dashboard,
  tenant switching, viewer + warehouse_staff restrictions, responsive
  viewports, CSV import, team, auth all green against the real stack.

- **7.3 Bruno API collection** (2026-12-08): `bruno/` is generated by
  `bruno/generate.mjs` (`node generate.mjs` from inside `bruno/` — the
  generator is the source of truth; never hand-edit .bru files) into
  15 numbered folders / 128 requests covering every route in design
  §2.2.2 (79 endpoints) plus 12 error cases (401/403/404/409/422/429),
  an 11-login rate-limit sequence, and a 4-request epilogue (member
  delete, last-owner 409, logout). Re-runnable: every run mints unique
  emails/SKUs/idempotency keys via `Date.now()` in pre-request scripts
  (dev compose raises REGISTER_RATE_LIMIT_PER_HOUR to 200); runtime vars
  chain owner→org→catalog→stock→PO/SO→import→audit. Second entities
  (product2/supplier2/customer2/wh3/po2/so2/rule2) exist only to exercise
  archive/cancel/delete without breaking the primary chain.
  **Bruno CLI 4.4.0 grammar findings** (each cost a debug iteration):
  script blocks are `script:pre-request`/`script:post-response`; assert
  values split on the first space with the operator first
  (`res.status: eq 200`); the `tests` block has a SEPARATE scope from the
  post-response script (re-parse `res.body` inside every test); multipart
  files are `file: @file(./fixtures/import.csv)` with the path relative
  to the collection root; and — the last 422 — the request-block body
  mode must be the camelCase internal name `body: multipartForm` (CLI
  utils/bru.js:123 copies the raw string and prepare-request.js compares
  `=== 'multipartForm'`; the hyphenated `body: multipart-form` silently
  sends a 0-byte body → FastAPI 422). Diagnosed empirically: raw fetch of
  the same CSV → 201 proved the API fine, then a throwaway echo server
  captured Bruno sending 0 bytes with x-www-form-urlencoded (debug
  collection + echo deleted after use). The analytics trend test sums
  across the 14 zero-filled daily buckets (DEFAULT_TREND_DAYS) instead
  of points[0] — movements land in today's bucket; wh1 totals asserted
  exactly: inbound 104 (100 adjustment + 4 receive), outbound 12
  (10 transfer + 2 fulfill). Admin endpoints assert 403 with tenant
  credentials — dev has no platform admin; for full 200-path coverage
  flip one user via `UPDATE users SET is_platform_admin = true WHERE
  email = '...'` with admin credentials (as test_admin.py does).
  Evidence: from `bruno/`: `npx --yes @usebruno/cli run . -r --env dev`
  → **128/128 requests, 128/128 assertions, 16/16 tests PASS** (51.2s;
  third iteration over a dev DB already carrying two prior runs' data —
   re-runnability proven). Must run from inside `bruno/` ("You can run
  only at the root of a collection").

- **7.4 Full lint / typecheck / build / test matrix** (2026-12-08):
  the first repo-wide ruff run surfaced **312 findings**: 214× B008
  (FastAPI's `Depends()`/`File()` call-in-default-argument — framework
  idiom, false positive; added to the ignore list with a comment in
  pyproject.toml) plus 98 real ones. **Real src bugs fixed**:
  `core/logging.py` used `Any` in three annotations with no import —
  F821 undefined-name, latent NameError masked by Python 3.15's deferred
  annotation evaluation (the container import check proved it boots
  today; the missing import was still a static bug); `core/pagination.py`
  migrated to PEP 695 `class Page[T]`; `core/permissions.py` list
  concatenation → unpacking; dead `existing` local in
  `catalog/service.py:180`; dead Phase-1 scaffolding script
  `modules/_scaffold.py` deleted. Test hygiene (100 auto-fixed by
  `ruff --fix` + scoped `--unsafe-fixes` for RUF059/RUF012 renames, 5
  manual F841 sites inspected — two kept as bare side-effecting calls:
  `login(...)` sets the cookie jar in test_auth.py, `make_category(...
  "Other")` creates the category the CSV rows reference in
  test_imports.py): unused unpacked vars, one mutable class attribute →
  tuple, dead `th`/`login_response` locals removed.
  Evidence: `docker compose --profile tools run --rm -T backend ruff
  check .` → **All checks passed** (0 findings); `... backend python -m
  pytest` → **250 passed** (297.40s) — covering tests for every touched
  module (pagination Page serialization, catalog category update,
  imports permissions/update semantics, auth refresh rotation, tenant
  boundary). API restarted (`docker compose --profile dev restart api`).
  Frontend: `npm run lint` (oxlint) → **exit 0** (8 advisory warnings:
  fast-refresh export mixing, set-state-in-effect notes — no errors);
  `npx tsc -b` → **OK**; `npm run build` → **OK** (12.49s; >500 kB chunk
  warning is advisory — recharts). Honest scope notes: backend has no
  mypy configured (not run — not part of the project's toolchain;
  ruff covers static hygiene); frontend has no component/unit test
  runner configured (no vitest) — UI coverage is the 16-spec Playwright
  suite. **Quality audits** (grep evidence): zero `any` in frontend/src;
  zero TODO/FIXME/placeholder-endpoints ("placeholder" hits are HTML
  input placeholder attributes); zero mock data in shipped UI; 39
  `toast.success` call sites all fire inside React Query `onSuccess`
  (2xx-gated) with 11 `toast.error(describeApiError(...))` counterparts —
  no false success messages. 60 pre-existing >120-char lines (20 src /
  40 tests; dense one-liner SQL/assertions — the repo's ruff config
  ignores E501 by design). Post-restart E2E: `docker compose --profile
  dev run --rm -T e2e` → **16 passed** (2.0m), exit 0 (first attempt's
  summary was lost to pipe buffering — rerun with in-container log file
  captured the full output; log artifact deleted after use).

- **7.5 Backup/restore + Compose app services** (2026-12-08): compose
  chain is now db:healthcheck → **migrate** (new dev-profile service
  running `alembic upgrade head` with the MIGRATION_DB_USER credentials
  via the existing `settings.migration_database_url`; exits after
  applying) → api (new healthcheck: Python-urllib GET /health/live,
  24×5s retries; `depends_on migrate:
  service_completed_successfully`; image now runs the unprivileged
  `app` user uid=1000 — Dockerfile.tools gained a USER after install;
  the tools-profile `backend` service overrides `user: root` because
  ruff --fix/pytest caches write into the bind mount) → web (now gated
  on `api: service_healthy` instead of service_started). The web dev
  container stays the stock node image (dev-only; production frontend
  is a static build — documented in deployment notes). Migrations were
  previously ad-hoc `docker compose run --rm backend alembic upgrade
  head`; the dedicated step makes `up` self-migrating. Image rebuilt
  (`DOCKER_CONFIG="$PWD/.docker-config" docker build -f
  backend/Dockerfile.tools -t inventoryos-backend backend`); bind-mount
  write as uid 1000 verified via compose run (works — Docker Desktop
  file sharing grants it). **Backup/restore**: `pg_dump -U
  inventoryos_admin inventoryos -f /tmp/dev-backup.sql` (1,388,633
  bytes; MSYS mangles `-f /tmp` args, so all db commands run inside
  `sh -c`) → `createdb inventoryos_restore` → `psql -f` restore clean
  → 10/10 key-table row counts identical (organizations 351, users
  426, organization_members 427, products 135, product_variants 139,
  inventory_levels 97, stock_movements 161, purchase_orders 25,
  sales_orders 24, import_jobs 16) → scratch DB dropped. Dev volume
  untouched throughout (no `down -v` ever).
  Evidence: `docker compose --profile dev config --quiet` → OK;
  `docker compose --profile dev up -d` → migrate completes, api
  recreated → **(healthy)**, web starts behind the healthy gate (the
  `up` also runs the dev-profile e2e service once: 15/16 — the imports
  failure was warmup-transient, passed solo in 20.5s);
  `docker compose --profile dev restart` (safe restart) → db healthy +
  api healthy + web up, data persisted (products 135 / stock_movements
  161 unchanged; org/user counts only grew because the restart re-ran
  the e2e suite registering fresh tenants); post-restart e2e →
  **16 passed (1.8m), exit 0**; host URLs reachable: health/live
  127.0.0.1:8000 → **200**, web 127.0.0.1:5173 → **200**, db published
  127.0.0.1:5434.

- **7.6 Documentation and deferred-scope statement** (2026-12-08): all four
  doc artifacts finalized and cross-checked against the shipped system.
  **docs/openapi.json** — NEW: exported from the live app (`python -c
  "...create_app().openapi()..."` in the tools container): OpenAPI 3.1, 67
  paths / 88 route-methods / 111 schemas. **docs/erd.md** — REWRITTEN from
  the Phase-1 stub to a full Mermaid ERD of all 33 business tables,
  generated from the live `information_schema` (table list + per-table
  column dumps + FK graph); five first-draft errors caught by that
  cross-check and fixed (no `inventory_levels.version` optimistic-lock
  column; `stock_movements` uses `type`/`reference_type`/`reference_id`/
  `actor_id`, not `reason`/`source_id`; `product_suppliers` has no
  `warehouse_id`; `idempotency_keys` uses `scope`/`response_snapshot`;
  receipt/fulfillment item tables reference `order_item_id`, not
  `variant_id`; `audit_logs.actor_id`; `organization_members` composite
  PK without surrogate id; invitation lifecycle via `used_at`/`expires_at`
  rather than a status column). Structural validation:
  `node scripts/validate-erd.cjs` (NEW throwaway-grade checker) →
  **32 entity blocks, 54 relationships, 0 syntax errors** (its first run
  rejected every line — a CRLF bug in the checker itself, fixed by
  normalizing line endings). **docs/api.md** — REWRITTEN: conventions,
  idempotency + auth semantics, and the full 88-route-method surface
  table extracted programmatically from openapi.json (auth, organizations
  & team, catalog, inventory, purchasing, sales, analytics, imports,
  audit/admin). **README.md** — finalized: self-migrating dev stack
  (healthcheck chain db→migrate→api→web, one-shot e2e on `up`, non-root
  api container), backup/restore commands (the exact verified 7.5
  sequence), 7-step sample onboarding, Bruno + ruff + full test commands
  (all exercised this phase), **"Local security exceptions"** (plain-HTTP
  cookies — verified against `config.cookie_secure`/security.py
  `set_auth_cookies(secure=...)`; CSRF-over-HTTP caveat; **email delivery
  not wired, invitation tokens surfaced in dev builds only — the
  pre-production requirement per spec §4.3(10))**, the **deferred-
  functionality list** (all 13 spec §1.4 items, no placeholder UI), and
  **production deployment notes** (private DB, TLS, managed backups,
  secret management, migration release step, prod rate limits — with the
  explicit "local Docker is not a production deployment" statement).
  Doc verification: every documented command was executed this session
  (up/ps/restart, backups, pytest, ruff, tsc, build, e2e, bruno) or in
  the phase that introduced it (gen_env/bootstrap_roles — files
  confirmed present); claims cross-checked against code/config; longest
  new line ≤120 chars.

- **7.7 Final acceptance scenario** (2026-12-08): executed end-to-end via
  `scripts/acceptance.cjs` (NEW — Node ≥18 built-in fetch; two modes:
  full scenario, and post-restart `verify` that re-reads the saved
  `.acceptance-state.json`). Scenario per tasks.md §7.7 / spec §5.1:
  two independent vendors register (fresh `Date.now()` emails → the
  script is re-runnable), create orgs (A: USD/UTC, B: EUR/Berlin) and
  **different catalog structures** (A: Apparel>Shirts + material(text);
  B: Electronics>Accessories + wattage(number)), each with own unit and
  warehouse; the **same SKU `ACCEPT-WIDGET-1` created independently in
  both tenants**; stock received two ways (opening adjustment +100,
  purchase-order submit→receive +20); stock sold via sales-order
  confirm→fulfill (A: −30, B: −10). Script-side bugs found and fixed
  during the runs (kept as honest evidence): `summarizeDash` used
  invented field names — real `DashboardSummaryResponse` fields are
  `total_active_skus` / `on_hand_by_unit` (verified against
  analytics/schemas.py), and the dashboard check was strengthened to
  assert exact values (90/110), not mere inequality; the re-login check
  compared `me.json.email`, but `/auth/me` nests it as `user.email` and
  the API lowercases emails → comparison is now case-insensitive.
  **Full run: `node scripts/acceptance.cjs` → ALL 42 CHECKS PASSED**
  (register/org 201×4; catalog/units/warehouses 201×14; adjustment,
  PO, PO submit, PO receive 201/200 ×2; customer, SO, SO confirm, SO
  fulfill ×2; **on_hand A = 90, B = 110** via GET /inventory/levels;
  dashboards 200 + isolated: A `on_hand_by_unit pcs 90.000000`,
  B `pcs 110.000000`, `total_active_skus 1` each; cross-tenant
  product-id read → **404 (existence hidden)**; SKU search shows only
  the caller's own copy of the identical SKU — 1 item).
  **Persistence across restart** (safe restart only — `down -v` never
  used): `docker compose --profile dev restart` → api healthy after
  ~3 health polls (health/live **200**, web **200**), then
  `node scripts/acceptance.cjs verify` → **ALL 9 CHECKS PASSED**:
  both vendors re-login after restart (me: 200, matching email),
  dashboards byte-identical to the pre-restart snapshot, on_hand still
  90 / 110, cross-tenant read still 404.
  **No placeholder endpoints or false success messages** (AGENTS.md
  §11): re-confirmed via the 7.4 audits (frontend: zero `any`, zero
  mock data, all 39 `toast.success` calls inside React Query
  `onSuccess` only; OpenAPI surface: 88 real route-methods, no stubs)
  and by this scenario asserting real status codes and real stock math
  end-to-end — the only failures observed this phase were two
  script-side bugs (field name, email case), both fixed before the
  recorded green runs. Run artifact `.acceptance-state.json` (contains
  only test credentials) added to .gitignore.

- **Pre-production code review** (2026-12-08, post-MVP): two deep
  Code_Reviewer passes (backend, frontend) + a safety-audit pipeline
  attempt. Full findings in `.review-backend.json` /
  `.review-frontend.json`. **Backend verdict was NOT READY (1 blocker);
  frontend verdict was PRODUCTION READY (0 blockers).** The audit
  pipeline itself proved unreliable in this sandbox (its sub-sessions
  time out at 300s; its single completed module — catalog/party —
  reported 0 defects) and was superseded by the reviewer runs, which
  explicitly covered the security surface (RLS fail-closed+FORCED,
  transaction-local tenant context, no IDOR paths, bound params only,
  commit-barrier middleware intact, Argon2id, refresh-family rotation,
  Decimal money).
  **BLK-1 (fixed)**: duplicate `variant_id` lines in one receive/fulfill
  payload each passed the per-line outstanding check against the same
  stale in-memory quantity (6+6 vs 10 passed), summed into stock/receipts
  while the second UPDATE overwrote the first — order bookkeeping said 6
  while the ledger said 12 (silent divergence). Fix: reject duplicate
  lines with 422 before any write in `purchasing/service.py`
  (receive_goods) and `sales/service.py` (fulfill_order), mirroring the
  existing create-order `seen_variants` check; regression tests
  `test_duplicate_variant_lines_rejected_nothing_recorded` in both
  test files assert 422 + nothing recorded + a valid follow-up posting.
  **MED-1 (fixed)**: no catch-all error handler — unhandled exceptions
  returned Starlette's plain-text 500, bypassing the envelope and
  request-id correlation. Fix: `@app.exception_handler(Exception)` in
  `core/errors.py` logs the traceback (server side) and returns the
  standard `internal_error` envelope (no internals leaked).
  **MED-2 (fixed)**: `Settings.max_body_bytes` (2 MiB) was dead config.
  Fix: NEW `core/body_limit.py` pure-ASGI middleware (innermost, inside
  RequestIdMiddleware → the 413 envelope carries X-Request-Id) rejects
  declared oversized JSON bodies before the app reads them; multipart
  uploads are exempt because the import module enforces its own
  friendlier 5 MB / 5000-row `file_too_large` gates (discovered when the
  middleware pre-empted `test_file_gates` — the exemption preserves the
  domain error). Tests in NEW
  `tests/integration/test_platform_hardening.py` (oversized 413; small
  pass-through 422; GET health 200; multipart 401 not 413; unhandled
  500 envelope hides internals, keeps request id).
  **HIGH-1 (documented)**: rate limits keyed on `request.client.host`
  collapse to one shared bucket behind a reverse proxy. Local stack has
  no proxy, so this is a deployment-topology concern — README production
  notes now specify uvicorn `--proxy-headers` +
  `--forwarded-allow-ips`.
  **Not fixed (accepted, LOW/UX)**: naive from/to datetimes in two list
  endpoints; in-process rate limiter across replicas; plain BaseModel on
  auth/org requests; frontend picker queries cap at 100 rows with no
  search/hint (mid-size tenant friction — search combobox recommended
  before onboarding large catalogs); dialog backdrop dismiss while busy.
  Verification: ruff all-checks PASS; full suite **256 passed, exit 0**
  (250 prior + 6 new); api container restarted and live-probed —
  oversized login POST → **413 payload_too_large envelope with
  request_id** (3000030 bytes vs 2097152 limit), health/live 200;
  acceptance verify 9/9 + full scenario 42/42 PASS against the deployed
  fixes.

### Next

- None — all phases delivered. 7.1–7.7 complete; tasks.md has no
  remaining open items. The MVP runs as a self-migrating, health-gated
  compose stack with the full test pyramid green (pytest 250, bruno
  128/128, e2e 16/16, acceptance 42/42 + post-restart verify 9/9).

### Blockers

- None current. Same sandbox workarounds as Phase 2 (containerized tooling, `-T`,
  in-container e2e). After backend code changes, restart the api service
  (`docker compose --profile dev restart api`) — it runs without --reload.
