# API Documentation

All business routes are under `/api/v1`. Interactive OpenAPI docs: `/docs`
(served by the running API). The machine-readable spec is exported at
[`docs/openapi.json`](openapi.json) (OpenAPI 3.1, 67 paths / 88 route-methods /
111 schemas) and a ready-to-run request collection lives in [`bruno/`](../bruno/)
(see the README).

## Conventions

- Typed request/response schemas; money and quantities travel as JSON strings and
  are parsed to `Decimal` server-side (floats rejected).
- Standard error envelope:

```json
{ "error": { "code": "not_found", "message": "...", "request_id": "...", "details": [] } }
```

- Status codes: 400 missing tenant context, 401 unauthenticated, 403 forbidden,
  404 missing, 409 conflict, 413 too large, 422 invalid input, 429 rate limited,
  503 degraded.
- List endpoints: `limit` (default 20, max 100) / `offset` pagination with stable
  sort `(created_at, id)`, plus `q` search and entity-specific filters.
- Tenant-scoped routes require `X-Organization-Id`, verified against an active
  membership server-side on every request.
- Stock-mutating requests (adjustments, transfers, PO receive, SO fulfill)
  accept an `Idempotency-Key` header; adjustments and transfers REQUIRE it
  (missing → 422). Same key + same payload replays the stored response (200);
  same key + different payload → 409 `idempotency_key_conflict`.
- Auth: access tokens are `Authorization: Bearer` JWTs; refresh/logout rely on
  `refresh_token` HttpOnly cookies plus the `X-CSRF-Token` header (double-submit
  cookie). See README "Local security exceptions" for the dev HTTP caveats.

## Health (outside /api/v1)

| Route | Behavior |
|---|---|
| GET /health/live | 200 always |
| GET /health/ready | 200 with SELECT 1; 503 `{"status":"degraded","db":"down"}` when unavailable |

## Surface (88 route-methods)

### Auth — /api/v1/auth
| Method | Route |
|---|---|
| POST | /register (rate-limited per IP) |
| POST | /login (rate-limited per IP+email) |
| POST | /refresh (rotates refresh cookie; CSRF header) |
| POST | /logout (revokes refresh session; CSRF header) |
| GET | /me (identity + memberships) |

### Organizations & team — /api/v1/organizations
| Method | Route |
|---|---|
| GET/POST | / (create requires name, currency, timezone) |
| GET/PATCH | /{organization_id} |
| GET/POST | /{organization_id}/invitations |
| DELETE | /{organization_id}/invitations/{invitation_id} |
| POST | /invitations/accept (top-level, token-authenticated) |
| GET | /{organization_id}/members |
| PATCH/DELETE | /{organization_id}/members/{user_id} (last-owner guard: 409) |

### Catalog — /api/v1
| Method | Route |
|---|---|
| GET/POST | /categories |
| GET | /categories/tree |
| PATCH | /categories/{category_id} |
| POST | /categories/{category_id}/archive |
| GET/POST | /attribute-definitions |
| PATCH | /attribute-definitions/{attribute_id} |
| POST | /attribute-definitions/{attribute_id}/archive |
| GET/POST | /units |
| PATCH | /units/{unit_id} |
| GET/POST | /products |
| GET/PATCH | /products/{product_id} |
| POST | /products/{product_id}/archive |
| GET/POST | /products/{product_id}/variants |
| PATCH | /variants/{variant_id} |
| POST | /variants/{variant_id}/archive |
| GET/POST | /variants/{variant_id}/suppliers |
| DELETE | /variants/{variant_id}/suppliers/{supplier_id} |
| GET/POST | /suppliers |
| GET/PATCH | /suppliers/{supplier_id} |
| POST | /suppliers/{supplier_id}/archive |
| GET/POST | /customers |
| GET/PATCH | /customers/{customer_id} |
| POST | /customers/{customer_id}/archive |
| GET/POST | /warehouses |
| GET/PATCH | /warehouses/{warehouse_id} |
| POST | /warehouses/{warehouse_id}/archive |

### Inventory — /api/v1
| Method | Route |
|---|---|
| GET | /inventory/levels (filters: variant, warehouse, below threshold) |
| GET | /inventory/movements (filters: variant, warehouse, type, date) |
| POST | /inventory/adjustments (Idempotency-Key REQUIRED) |
| POST | /inventory/transfers (Idempotency-Key REQUIRED) |
| GET/POST | /reorder-rules |
| PATCH/DELETE | /reorder-rules/{rule_id} |

### Purchasing — /api/v1/purchase-orders
| Method | Route |
|---|---|
| GET/POST | / |
| GET | /{order_id} |
| POST | /{order_id}/submit, /{order_id}/receive, /{order_id}/cancel |

### Sales — /api/v1/sales-orders
| Method | Route |
|---|---|
| GET/POST | / |
| GET | /{order_id} |
| POST | /{order_id}/confirm, /{order_id}/fulfill, /{order_id}/cancel |

### Analytics & dashboard — /api/v1
| Method | Route |
|---|---|
| GET | /dashboard/summary (from/to/warehouseId filters) |
| GET | /analytics/stock-movements (daily zero-filled buckets; warehouseId) |
| GET | /analytics/low-stock (paginated InventoryLevelResponse) |

### CSV imports — /api/v1/imports
| Method | Route |
|---|---|
| POST | /products/preview (multipart `file`, → 201 job + row validation) |
| POST | /products/commit (validated jobs only; re-commit → 409 import_stale) |
| GET | / (job list), /{job_id} (job detail) |

### Audit & platform admin — /api/v1
| Method | Route |
|---|---|
| GET | /audit-logs (audit.read: owner + inventory_manager) |
| GET | /admin/organizations (platform admin only; tenants get 403) |
| POST | /admin/organizations/{organization_id}/suspend, /reactivate |