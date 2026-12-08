# Entity-Relationship Diagram

Generated from the shipped schema (Alembic migrations `0001`–`0007`, verified
against the live PostgreSQL 18 `information_schema` on 2026-12-08). 33 business
tables; `alembic_version` omitted.

## Conventions

- UUID primary keys (`gen_random_uuid()`), UTC `timestamptz`, NUMERIC(18,4) money /
  NUMERIC(18,6) quantities (never float).
- Every business-owned row: non-null `organization_id` (tenant ownership).
- Tenant-scoped parents: `UNIQUE(organization_id, id)`; child FKs are composite
  `(organization_id, parent_id)` so cross-tenant links are impossible at the
  storage layer.
- RLS ENABLED + FORCED on every tenant-owned table (`USING` + `WITH CHECK`);
  the app role is NOBYPASSRLS.
- Archive (`status`/`archived_at`) instead of delete for referenced business
  records; `stock_movements` is strictly append-only.

## Diagram

Only identifying columns are shown (PK, tenant FK, parents, key business
fields). Every `organization_id` column references `organizations.id`.

```mermaid
erDiagram
    users ||--o{ organization_members : "joins"
    organizations ||--o{ organization_members : "has"
    organizations ||--|| organization_settings : "1:1"
    organizations ||--o{ invitations : "issues"
    users ||--o{ refresh_sessions : "opens"
    organizations ||--o{ audit_logs : "records"
    users ||--o{ audit_logs : "actors"
    organizations ||--o{ categories : "roots"
    categories ||--o{ categories : "parent of"
    categories ||--o{ attribute_definitions : "defines"
    organizations ||--o{ units_of_measure : "units"
    organizations ||--o{ products : "catalog"
    categories ||--o{ products : "classifies"
    products ||--o{ product_variants : "variants"
    units_of_measure ||--o{ product_variants : "measures"
    products ||--o{ audit_logs : "on attributes (JSONB)"
    organizations ||--o{ suppliers : "parties"
    organizations ||--o{ customers : "parties"
    organizations ||--o{ warehouses : "stocks"
    product_variants ||--o{ product_suppliers : "sourced"
    suppliers ||--o{ product_suppliers : "supplies"

    product_variants ||--o{ inventory_levels : "on_hand"
    warehouses ||--o{ inventory_levels : "per warehouse"
    product_variants ||--o{ reorder_rules : "thresholds"
    warehouses ||--o{ reorder_rules : "at"
    product_variants ||--o{ stock_movements : "moves"
    warehouses ||--o{ stock_movements : "in/out"
    organizations ||--o{ stock_adjustments : "reasoned"
    stock_adjustments ||--o{ stock_adjustment_items : "lines"
    stock_adjustment_items }o--|| product_variants : ""
    stock_adjustment_items }o--|| warehouses : ""
    organizations ||--o{ stock_transfers : "immediate"
    warehouses ||--o{ stock_transfers : "source"
    warehouses ||--o{ stock_transfers : "destination"
    stock_transfers ||--o{ stock_transfer_items : "lines"
    stock_transfer_items }o--|| product_variants : ""
    organizations ||--o{ idempotency_keys : "replay-safe"
    organizations ||--o{ purchase_orders : "buys"
    suppliers ||--o{ purchase_orders : "from"
    purchase_orders ||--o{ purchase_order_items : "lines"
    purchase_order_items }o--|| product_variants : ""
    purchase_orders ||--o{ goods_receipts : "received (partial ok)"
    purchase_order_items ||--o{ goods_receipt_items : "receipt lines"
    goods_receipts ||--o{ goods_receipt_items : "lines"
    goods_receipts }o--|| warehouses : "into"
    organizations ||--o{ sales_orders : "sells"
    customers ||--o{ sales_orders : "to"
    sales_orders ||--o{ sales_order_items : "lines"
    sales_order_items }o--|| product_variants : ""
    sales_orders ||--o{ fulfillments : "fulfilled (partial ok)"
    sales_order_items ||--o{ fulfillment_items : "fulfillment lines"
    fulfillments ||--o{ fulfillment_items : "lines"
    fulfillments }o--|| warehouses : "from"
    organizations ||--o{ import_jobs : "csv imports"

    users {
        uuid id PK
        string email UK
        string password_hash
        string status "active|suspended"
        bool is_platform_admin "default false"
        timestamptz created_at
    }
    organizations {
        uuid id PK
        string name
        string slug UK
        string status "active|suspended"
        string currency "ISO 4217"
        string timezone
    }
    organization_members {
        uuid organization_id PK,FK "composite PK (organization_id, user_id)"
        uuid user_id PK,FK
        string role "owner|inventory_manager|warehouse_staff|purchasing_staff|sales_staff|viewer"
        string status "active|removed"
    }
    invitations {
        uuid id PK
        uuid organization_id FK
        string email
        string role
        uuid token_hash "sha256 of raw token"
        timestamptz expires_at "lifecycle: pending -> accepted (used_at) / cancelled / expired"
        timestamptz used_at "nullable"
    }
    refresh_sessions {
        uuid id PK
        uuid user_id FK
        uuid token_hash "rotated on refresh"
        timestamptz revoked_at "nullable"
    }
    audit_logs {
        uuid id PK
        uuid organization_id FK
        uuid actor_id FK "nullable (system)"
        string action "e.g. product.created"
        string entity_type
        uuid entity_id
        jsonb metadata
    }
    categories {
        uuid id PK
        uuid organization_id FK
        string name
        uuid parent_id FK "nullable, same tenant"
    }
    attribute_definitions {
        uuid id PK
        uuid organization_id FK
        uuid category_id FK
        string key
        string label
        string data_type "text|number|boolean|select"
        bool required
        jsonb options "select only"
        string status "active|archived"
    }
    units_of_measure {
        uuid id PK
        uuid organization_id FK
        string code UK-per-tenant
        int precision
    }
    products {
        uuid id PK
        uuid organization_id FK
        uuid category_id FK
        string name
        string description
        string status "active|archived"
        jsonb attributes "validated against definitions"
    }
    product_variants {
        uuid id PK
        uuid organization_id FK
        uuid product_id FK
        string sku UK-per-tenant
        uuid unit_id FK
        numeric cost_price "NUMERIC(18,4)"
        numeric sale_price "NUMERIC(18,4)"
        string barcode "nullable"
        jsonb option_values
        string status "active|archived"
    }
    product_suppliers {
        uuid id PK
        uuid organization_id FK
        uuid variant_id FK
        uuid supplier_id FK

        string supplier_sku
        int lead_time_days
    }
    suppliers {
        uuid id PK
        uuid organization_id FK
        string name
        string email
        string status
    }
    customers {
        uuid id PK
        uuid organization_id FK
        string name
        string email
        string status
    }
    warehouses {
        uuid id PK
        uuid organization_id FK
        string code UK-per-tenant
        string name
        string status "active|archived"
    }
    inventory_levels {
        uuid id PK
        uuid organization_id FK
        uuid variant_id FK
        uuid warehouse_id FK
        numeric on_hand "NUMERIC(18,6), invariant = sum(movements)"

    }
    reorder_rules {
        uuid id PK
        uuid organization_id FK
        uuid variant_id FK
        uuid warehouse_id FK
        numeric threshold
        numeric reorder_quantity
    }
    stock_movements {
        uuid id PK
        uuid organization_id FK
        uuid variant_id FK
        uuid warehouse_id FK
        numeric quantity "signed; >0 inbound, <0 outbound"
        string type "adjustment|transfer_in|transfer_out|receipt|fulfillment"
        string reference_type "originating entity"
        uuid reference_id
        uuid actor_id "nullable (system)"
        string idempotency_key "nullable, for replay tracing"
        timestamptz occurred_at
    }
    stock_adjustments {
        uuid id PK
        uuid organization_id FK
        string reason
        string reference
        string status
        string idempotency_key
    }
    stock_adjustment_items {
        uuid id PK
        uuid organization_id FK
        uuid adjustment_id FK
        uuid variant_id FK
        uuid warehouse_id FK
        numeric quantity
    }
    stock_transfers {
        uuid id PK
        uuid organization_id FK
        uuid source_warehouse_id FK
        uuid destination_warehouse_id FK
        string status
        string idempotency_key
    }
    stock_transfer_items {
        uuid id PK
        uuid organization_id FK
        uuid transfer_id FK
        uuid variant_id FK
        numeric quantity
    }
    idempotency_keys {
        uuid id PK
        uuid organization_id FK
        string scope "tenant + route"
        string key "UK per scope"
        string request_fingerprint "payload hash; conflict -> 409"
        jsonb response_snapshot "replayed -> 200"
    }
    purchase_orders {
        uuid id PK
        uuid organization_id FK
        uuid supplier_id FK
        string reference
        string status "draft|submitted|received|cancelled"
    }
    purchase_order_items {
        uuid id PK
        uuid organization_id FK
        uuid order_id FK
        uuid variant_id FK
        numeric ordered_quantity
        numeric unit_cost
        numeric received_quantity "tracks partial receipts"
    }
    goods_receipts {
        uuid id PK
        uuid organization_id FK
        uuid order_id FK "purchase order"
        uuid warehouse_id FK
        string status
        string idempotency_key
    }
    goods_receipt_items {
        uuid id PK
        uuid organization_id FK
        uuid receipt_id FK
        uuid order_item_id FK
        numeric quantity "partial receipts allowed"
    }
    sales_orders {
        uuid id PK
        uuid organization_id FK
        uuid customer_id FK
        string reference
        string status "draft|confirmed|fulfilled|cancelled"
    }
    sales_order_items {
        uuid id PK
        uuid organization_id FK
        uuid order_id FK
        uuid variant_id FK
        numeric ordered_quantity
        numeric unit_price
        numeric fulfilled_quantity "tracks partial fulfillments"
    }
    fulfillments {
        uuid id PK
        uuid organization_id FK
        uuid order_id FK "sales order"
        uuid warehouse_id FK
        string status
        string idempotency_key
    }
    fulfillment_items {
        uuid id PK
        uuid organization_id FK
        uuid fulfillment_id FK
        uuid order_item_id FK
        numeric quantity "partial fulfillments allowed"
    }
    import_jobs {
        uuid id PK
        uuid organization_id FK
        uuid user_id FK
        string filename
        string status "validating|validated|committed|rejected|failed"
        jsonb rows_data "validated rows awaiting commit"
        jsonb counts "valid/invalid; created/updated/skipped/failed"
    }
```

## Stock integrity invariant

`inventory_levels.on_hand = SUM(stock_movements.quantity)` per
`(organization_id, variant_id, warehouse_id)`. Maintained inside the same
transaction by `StockService.apply`; `stock_movements` rows are never updated
or deleted. `scripts/reconcile.py` verifies the invariant (and can repair a
deliberately diverged balance); the app role has no UPDATE/DELETE privilege on
`stock_movements` at the database level.