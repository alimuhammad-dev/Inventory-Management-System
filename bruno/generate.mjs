#!/usr/bin/env node
/**
 * Generates the InventoryOS Bruno API collection.
 *
 * The generated .bru files are the deliverable consumed by the Bruno CLI
 * (`npx @usebruno/cli run bruno -r --env dev`); this script exists so the
 * whole collection can be regenerated or restructured consistently.
 *
 * Usage:  node bruno/generate.mjs
 */
import { mkdirSync, writeFileSync, rmSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = dirname(fileURLToPath(import.meta.url));
const API = "{{baseUrl}}/api/v1";

// ---------------------------------------------------------------------------
// Shared script fragments. The Bruno "safe" sandbox provides standard JS
// globals plus bru / res / expect / test.
// ---------------------------------------------------------------------------
const PARSE = 'const body = typeof res.body === "string" ? JSON.parse(res.body || "{}") : (res.body || {});';
const CSRF = [
  'const raw = res.headers["set-cookie"] ?? res.headers["Set-Cookie"] ?? "";',
  'const sc = Array.isArray(raw) ? raw.join("; ") : String(raw);',
  'const m = sc.match(/csrf_token=([^;]+)/);',
  'if (m) { bru.setVar("csrfToken", m[1]); }',
].join("\n");
const TBODY = 'const b = typeof res.body === "string" ? JSON.parse(res.body || "{}") : (res.body || {});';
const TITEMS = "const items = Array.isArray(b) ? b : (b.items || []);";
const T = (name, lines) => [`test("${name}", () => {`, ...lines, "});"].join("\n");

// Owner context: bearer token + organization header.
const O = { tokenVar: "ownerToken", org: true };

// ---------------------------------------------------------------------------
// .bru rendering
// ---------------------------------------------------------------------------
function render(spec) {
  const lines = [];
  lines.push("meta {");
  lines.push(`  name: ${spec.name}`);
  lines.push("  type: http req");
  lines.push(`  seq: ${spec.seq}`);
  lines.push("}");
  lines.push("");
  lines.push(`${spec.method} {`);
  lines.push(`  url: ${spec.url}`);
  if (spec.json !== undefined) lines.push("  body: json");
  if (spec.multipart) lines.push("  body: multipartForm");
  if (spec.tokenVar) lines.push("  auth: bearer");
  lines.push("}");
  lines.push("");
  const headers = { ...(spec.headers || {}) };
  if (spec.org) headers["X-Organization-Id"] = "{{orgId}}";
  if (Object.keys(headers).length > 0) {
    lines.push("headers {");
    for (const [k, v] of Object.entries(headers)) lines.push(`  ${k}: ${v}`);
    lines.push("}");
    lines.push("");
  }
  if (spec.tokenVar) {
    lines.push("auth:bearer {");
    lines.push(`  token: {{${spec.tokenVar}}}`);
    lines.push("}");
    lines.push("");
  }
  if (spec.json !== undefined) {
    lines.push("body:json {");
    const text = typeof spec.json === "string" ? spec.json : JSON.stringify(spec.json, null, 2);
    for (const l of text.split("\n")) lines.push(`  ${l}`);
    lines.push("}");
    lines.push("");
  }
  if (spec.multipart) {
    lines.push("body:multipart-form {");
    lines.push(`  file: ${spec.multipart}`);
    lines.push("}");
    lines.push("");
  }
  if (spec.pre) {
    lines.push("script:pre-request {");
    for (const l of spec.pre.split("\n")) lines.push(`  ${l}`);
    lines.push("}");
    lines.push("");
  }
  if (spec.post) {
    lines.push("script:post-response {");
    for (const l of spec.post.split("\n")) lines.push(`  ${l}`);
    lines.push("}");
    lines.push("");
  }
  lines.push("assert {");
  lines.push(`  res.status: eq ${spec.status}`);
  lines.push("}");
  if (spec.tests) {
    lines.push("");
    lines.push("tests {");
    for (const l of spec.tests.split("\n")) lines.push(`  ${l}`);
    lines.push("}");
  }
  lines.push("");
  return lines.join("\n");
}

// ---------------------------------------------------------------------------
// Collection definition. Folders run alphabetically; requests inside a folder
// run in seq order (filenames are prefixed to match). Runtime variables are
// chained with bru.setVar so every run is independent and re-runnable:
// emails and SKUs are unique per run, and the 429 case uses a per-run email.
// ---------------------------------------------------------------------------
const folders = [
  {
    name: "01-health",
    requests: [
      { name: "Health live", method: "get", url: "{{baseUrl}}/health/live", status: 200 },
      { name: "Health ready", method: "get", url: "{{baseUrl}}/health/ready", status: 200 },
    ],
  },
  {
    name: "02-auth",
    requests: [
      {
        name: "Register owner",
        method: "post",
        url: `${API}/auth/register`,
        pre: 'bru.setVar("ownerEmail", "bruno-owner-" + Date.now() + "@example.com");',
        json: { email: "{{ownerEmail}}", password: "{{ownerPassword}}" },
        post: [PARSE, 'bru.setVar("ownerToken", body.access_token);', 'bru.setVar("ownerUserId", body.user.id);', CSRF].join("\n"),
        status: 201,
      },
      {
        name: "Login owner",
        method: "post",
        url: `${API}/auth/login`,
        json: { email: "{{ownerEmail}}", password: "{{ownerPassword}}" },
        post: [PARSE, 'bru.setVar("ownerToken", body.access_token);', CSRF].join("\n"),
        status: 200,
      },
      {
        name: "Auth me",
        method: "get",
        url: `${API}/auth/me`,
        tokenVar: "ownerToken",
        post: PARSE,
        status: 200,
        tests: T("me returns the registered user", [TBODY, 'expect(b.user.email).to.equal(bru.getVar("ownerEmail"));']),
      },
      {
        name: "Refresh access token",
        method: "post",
        url: `${API}/auth/refresh`,
        headers: { "X-CSRF-Token": "{{csrfToken}}" },
        post: [PARSE, 'bru.setVar("ownerToken", body.access_token);', CSRF].join("\n"),
        status: 200,
      },
    ],
  },
  {
    name: "03-organizations",
    requests: [
      {
        name: "Create organization",
        method: "post",
        url: `${API}/organizations`,
        tokenVar: "ownerToken",
        pre: 'bru.setVar("orgName", "Bruno Org " + Date.now());',
        json: { name: "{{orgName}}", currency: "USD", timezone: "UTC", industry: "Retail" },
        post: [PARSE, 'bru.setVar("orgId", body.id);'].join("\n"),
        status: 201,
      },
      {
        name: "List my organizations",
        method: "get",
        url: `${API}/organizations`,
        tokenVar: "ownerToken",
        status: 200,
        tests: T("list contains the new org with owner role", [
          TBODY,
          TITEMS,
          'expect(items.some((m) => m.id === bru.getVar("orgId") && m.role === "owner")).to.equal(true);',
        ]),
      },
      {
        name: "Get organization",
        method: "get",
        url: `${API}/organizations/{{orgId}}`,
        tokenVar: "ownerToken",
        status: 200,
      },
      {
        ...O,
        name: "Patch organization",
        method: "patch",
        url: `${API}/organizations/{{orgId}}`,
        json: { industry: "Wholesale" },
        status: 200,
      },
    ],
  },
  {
    name: "04-team",
    requests: [
      {
        ...O,
        name: "Invite viewer",
        method: "post",
        url: `${API}/organizations/{{orgId}}/invitations`,
        pre: 'bru.setVar("viewerEmail", "bruno-viewer-" + Date.now() + "@example.com");',
        json: { email: "{{viewerEmail}}", role: "viewer" },
        post: [PARSE, 'bru.setVar("invitationToken", body.token);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "List invitations",
        method: "get",
        url: `${API}/organizations/{{orgId}}/invitations`,
        status: 200,
      },
      {
        name: "Register viewer",
        method: "post",
        url: `${API}/auth/register`,
        json: { email: "{{viewerEmail}}", password: "{{viewerPassword}}" },
        post: [PARSE, 'bru.setVar("viewerToken", body.access_token);', 'bru.setVar("viewerUserId", body.user.id);'].join("\n"),
        status: 201,
      },
      {
        name: "Accept invitation",
        method: "post",
        url: `${API}/invitations/accept`,
        tokenVar: "viewerToken",
        json: { token: "{{invitationToken}}" },
        status: 201,
      },
      {
        ...O,
        name: "List members",
        method: "get",
        url: `${API}/organizations/{{orgId}}/members`,
        status: 200,
        tests: T("organization has two members", [TBODY, TITEMS, "expect(items.length).to.equal(2);"]),
      },
      {
        ...O,
        name: "Change role to inventory_manager",
        method: "patch",
        url: `${API}/organizations/{{orgId}}/members/{{viewerUserId}}`,
        json: { role: "inventory_manager" },
        status: 200,
      },
      {
        ...O,
        name: "Change role back to viewer",
        method: "patch",
        url: `${API}/organizations/{{orgId}}/members/{{viewerUserId}}`,
        json: { role: "viewer" },
        status: 200,
      },
      {
        ...O,
        name: "Invite cancel target",
        method: "post",
        url: `${API}/organizations/{{orgId}}/invitations`,
        pre: 'bru.setVar("cancelEmail", "bruno-cancel-" + Date.now() + "@example.com");',
        json: { email: "{{cancelEmail}}", role: "viewer" },
        post: [PARSE, 'bru.setVar("cancelInvitationId", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "Cancel invitation",
        method: "delete",
        url: `${API}/organizations/{{orgId}}/invitations/{{cancelInvitationId}}`,
        status: 204,
      },
    ],
  },
  {
    name: "05-catalog",
    requests: [
      {
        ...O,
        name: "Create root category",
        method: "post",
        url: `${API}/categories`,
        json: { name: "Bruno Root" },
        post: [PARSE, 'bru.setVar("categoryId", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "Create child category",
        method: "post",
        url: `${API}/categories`,
        json: { name: "Bruno Child", parent_id: "{{categoryId}}" },
        post: [PARSE, 'bru.setVar("childCategoryId", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "List categories", method: "get", url: `${API}/categories?limit=10&offset=0`, status: 200 },
      {
        ...O,
        name: "Category tree",
        method: "get",
        url: `${API}/categories/tree`,
        status: 200,
        tests: T("tree contains the root category", [TBODY, 'expect(JSON.stringify(b)).to.include("Bruno Root");']),
      },
      {
        ...O,
        name: "Patch child category",
        method: "patch",
        url: `${API}/categories/{{childCategoryId}}`,
        json: { name: "Bruno Child Renamed" },
        status: 200,
      },
      { ...O, name: "Archive child category", method: "post", url: `${API}/categories/{{childCategoryId}}/archive`, status: 204 },
      {
        ...O,
        name: "Create required attribute brand",
        method: "post",
        url: `${API}/attribute-definitions`,
        json: { category_id: "{{categoryId}}", key: "brand", label: "Brand", data_type: "text", required: true },
        post: [PARSE, 'bru.setVar("attributeBrandId", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "Create single_select attribute color",
        method: "post",
        url: `${API}/attribute-definitions`,
        json: { category_id: "{{categoryId}}", key: "color", label: "Color", data_type: "single_select", options: ["Red", "Blue"] },
        post: [PARSE, 'bru.setVar("attributeColorId", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "List attribute definitions",
        method: "get",
        url: `${API}/attribute-definitions?category_id={{categoryId}}&limit=20`,
        status: 200,
        tests: T("both attributes are listed", [TBODY, TITEMS, "expect(items.length).to.be.at.least(2);"]),
      },
      {
        ...O,
        name: "Patch attribute definition",
        method: "patch",
        url: `${API}/attribute-definitions/{{attributeColorId}}`,
        json: { label: "Shade" },
        status: 200,
      },
      { ...O, name: "Archive attribute definition", method: "post", url: `${API}/attribute-definitions/{{attributeColorId}}/archive`, status: 204 },
      {
        ...O,
        name: "Create unit",
        method: "post",
        url: `${API}/units`,
        json: { code: "pcs", name: "Pieces", precision: 0 },
        post: [PARSE, 'bru.setVar("unitId", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "List units", method: "get", url: `${API}/units`, status: 200 },
      {
        ...O,
        name: "Patch unit",
        method: "patch",
        url: `${API}/units/{{unitId}}`,
        json: { name: "Piece" },
        status: 200,
      },
      {
        ...O,
        name: "Create product with variant",
        method: "post",
        url: `${API}/products`,
        pre: 'bru.setVar("sku", "BRUNO-" + Date.now());',
        json: {
          category_id: "{{categoryId}}",
          name: "Bruno Widget",
          description: "Widget made by Bruno",
          attributes: { brand: "BrunoWorks" },
          variants: [{ sku: "{{sku}}", unit_id: "{{unitId}}", cost_price: "1.00", sale_price: "2.50" }],
        },
        post: [PARSE, 'bru.setVar("productId", body.id);', 'bru.setVar("variantId", body.variants[0].id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "List products",
        method: "get",
        url: `${API}/products?q=Bruno&limit=10`,
        status: 200,
        tests: T("list contains the created product", [
          TBODY,
          TITEMS,
          'expect(items.some((p) => p.id === bru.getVar("productId"))).to.equal(true);',
        ]),
      },
      { ...O, name: "Get product", method: "get", url: `${API}/products/{{productId}}`, status: 200 },
      {
        ...O,
        name: "Patch product",
        method: "patch",
        url: `${API}/products/{{productId}}`,
        json: { description: "Updated by Bruno" },
        status: 200,
      },
      {
        ...O,
        name: "Create second product",
        method: "post",
        url: `${API}/products`,
        pre: 'bru.setVar("sku2", "BRUNO2-" + Date.now());',
        json: {
          category_id: "{{categoryId}}",
          name: "Bruno Gadget",
          attributes: { brand: "BrunoWorks" },
          variants: [{ sku: "{{sku2}}", unit_id: "{{unitId}}", cost_price: "2.00", sale_price: "3.00" }],
        },
        post: [PARSE, 'bru.setVar("product2Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "Archive second product", method: "post", url: `${API}/products/{{product2Id}}/archive`, status: 204 },
      {
        ...O,
        name: "List variants",
        method: "get",
        url: `${API}/products/{{productId}}/variants`,
        status: 200,
        tests: T("product has one variant", [TBODY, TITEMS, "expect(items.length).to.equal(1);"]),
      },
      {
        ...O,
        name: "Add second variant",
        method: "post",
        url: `${API}/products/{{productId}}/variants`,
        pre: 'bru.setVar("sku3", "BRUNO3-" + Date.now());',
        json: { sku: "{{sku3}}", unit_id: "{{unitId}}", cost_price: "1.20", sale_price: "2.80", option_values: { size: "M" } },
        post: [PARSE, 'bru.setVar("variant2Id", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "Patch variant",
        method: "patch",
        url: `${API}/variants/{{variantId}}`,
        json: { barcode: "4006381333931" },
        status: 200,
      },
      {
        ...O,
        name: "Create supplier",
        method: "post",
        url: `${API}/suppliers`,
        json: { name: "Bruno Supplier", email: "supplier@bruno.example" },
        post: [PARSE, 'bru.setVar("supplierId", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "List suppliers", method: "get", url: `${API}/suppliers?limit=10`, status: 200 },
      { ...O, name: "Get supplier", method: "get", url: `${API}/suppliers/{{supplierId}}`, status: 200 },
      {
        ...O,
        name: "Patch supplier",
        method: "patch",
        url: `${API}/suppliers/{{supplierId}}`,
        json: { name: "Bruno Supplier GmbH" },
        status: 200,
      },
      {
        ...O,
        name: "Create second supplier",
        method: "post",
        url: `${API}/suppliers`,
        json: { name: "Bruno Supplier Two" },
        post: [PARSE, 'bru.setVar("supplier2Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "Archive second supplier", method: "post", url: `${API}/suppliers/{{supplier2Id}}/archive`, status: 204 },
      {
        ...O,
        name: "Link variant supplier",
        method: "post",
        url: `${API}/variants/{{variantId}}/suppliers`,
        json: { supplier_id: "{{supplierId}}", supplier_sku: "SUP-BR-1", lead_time_days: 5 },
        status: 201,
      },
      {
        ...O,
        name: "List variant suppliers",
        method: "get",
        url: `${API}/variants/{{variantId}}/suppliers`,
        status: 200,
        tests: T("variant is linked to the supplier", [
          TBODY,
          TITEMS,
          'expect(items.length).to.equal(1);',
          'expect(items[0].supplier_id).to.equal(bru.getVar("supplierId"));',
        ]),
      },
      {
        ...O,
        name: "Unlink variant supplier",
        method: "delete",
        url: `${API}/variants/{{variantId}}/suppliers/{{supplierId}}`,
        status: 204,
      },
      { ...O, name: "Archive second variant", method: "post", url: `${API}/variants/{{variant2Id}}/archive`, status: 204 },
      {
        ...O,
        name: "Create customer",
        method: "post",
        url: `${API}/customers`,
        json: { name: "Bruno Customer", email: "customer@bruno.example" },
        post: [PARSE, 'bru.setVar("customerId", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "List customers", method: "get", url: `${API}/customers?limit=10`, status: 200 },
      { ...O, name: "Get customer", method: "get", url: `${API}/customers/{{customerId}}`, status: 200 },
      {
        ...O,
        name: "Patch customer",
        method: "patch",
        url: `${API}/customers/{{customerId}}`,
        json: { name: "Bruno Customer Ltd" },
        status: 200,
      },
      {
        ...O,
        name: "Create second customer",
        method: "post",
        url: `${API}/customers`,
        json: { name: "Bruno Customer Two" },
        post: [PARSE, 'bru.setVar("customer2Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "Archive second customer", method: "post", url: `${API}/customers/{{customer2Id}}/archive`, status: 204 },
      {
        ...O,
        name: "Create main warehouse",
        method: "post",
        url: `${API}/warehouses`,
        json: { code: "WH1", name: "Main Warehouse", address: "1 Bruno Street" },
        post: [PARSE, 'bru.setVar("wh1Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "List warehouses", method: "get", url: `${API}/warehouses?limit=10`, status: 200 },
      { ...O, name: "Get warehouse", method: "get", url: `${API}/warehouses/{{wh1Id}}`, status: 200 },
      {
        ...O,
        name: "Patch warehouse",
        method: "patch",
        url: `${API}/warehouses/{{wh1Id}}`,
        json: { address: "2 Bruno Street" },
        status: 200,
      },
      {
        ...O,
        name: "Create second warehouse",
        method: "post",
        url: `${API}/warehouses`,
        json: { code: "WH2", name: "Second Warehouse" },
        post: [PARSE, 'bru.setVar("wh2Id", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "Create third warehouse",
        method: "post",
        url: `${API}/warehouses`,
        json: { code: "WH3", name: "Doomed Warehouse" },
        post: [PARSE, 'bru.setVar("wh3Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "Archive third warehouse", method: "post", url: `${API}/warehouses/{{wh3Id}}/archive`, status: 204 },
    ],
  },
  {
    name: "06-inventory",
    requests: [
      {
        ...O,
        name: "Opening stock adjustment",
        method: "post",
        url: `${API}/inventory/adjustments`,
        pre: 'bru.setVar("adjustmentKey", "bruno-adj-" + Date.now());',
        headers: { "Idempotency-Key": "{{adjustmentKey}}" },
        json: { reason: "opening stock", lines: [{ variant_id: "{{variantId}}", warehouse_id: "{{wh1Id}}", quantity: 100 }] },
        post: [PARSE, 'bru.setVar("adjustmentId", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "Replay same adjustment (idempotent)",
        method: "post",
        url: `${API}/inventory/adjustments`,
        headers: { "Idempotency-Key": "{{adjustmentKey}}" },
        json: { reason: "opening stock", lines: [{ variant_id: "{{variantId}}", warehouse_id: "{{wh1Id}}", quantity: 100 }] },
        status: 200,
      },
      {
        ...O,
        name: "Levels after replay",
        method: "get",
        url: `${API}/inventory/levels?variantId={{variantId}}&warehouseId={{wh1Id}}`,
        status: 200,
        tests: T("replay did not double-apply stock", [
          TBODY,
          TITEMS,
          "expect(items.length).to.equal(1);",
          "expect(Number(items[0].on_hand)).to.equal(100);",
        ]),
      },
      {
        ...O,
        name: "Transfer stock to second warehouse",
        method: "post",
        url: `${API}/inventory/transfers`,
        pre: 'bru.setVar("transferKey", "bruno-tr-" + Date.now());',
        headers: { "Idempotency-Key": "{{transferKey}}" },
        json: {
          source_warehouse_id: "{{wh1Id}}",
          destination_warehouse_id: "{{wh2Id}}",
          lines: [{ variant_id: "{{variantId}}", quantity: 10 }],
        },
        status: 201,
      },
      {
        ...O,
        name: "List movements",
        method: "get",
        url: `${API}/inventory/movements?variantId={{variantId}}&limit=20`,
        status: 200,
        tests: T("adjustment and transfer movements are recorded", [TBODY, TITEMS, "expect(items.length).to.be.at.least(2);"]),
      },
      {
        ...O,
        name: "Create reorder rule",
        method: "post",
        url: `${API}/reorder-rules`,
        json: { variant_id: "{{variantId}}", warehouse_id: "{{wh1Id}}", threshold: 95, reorder_quantity: 25 },
        post: [PARSE, 'bru.setVar("rule1Id", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "List reorder rules",
        method: "get",
        url: `${API}/reorder-rules?variantId={{variantId}}`,
        status: 200,
        tests: T("reorder rule is listed", [TBODY, TITEMS, "expect(items.length).to.be.at.least(1);"]),
      },
      {
        ...O,
        name: "Patch reorder rule",
        method: "patch",
        url: `${API}/reorder-rules/{{rule1Id}}`,
        json: { reorder_quantity: 30 },
        status: 200,
      },
      {
        ...O,
        name: "Create second reorder rule",
        method: "post",
        url: `${API}/reorder-rules`,
        json: { variant_id: "{{variantId}}", warehouse_id: "{{wh2Id}}", threshold: 5, reorder_quantity: 10 },
        post: [PARSE, 'bru.setVar("rule2Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "Delete second reorder rule", method: "delete", url: `${API}/reorder-rules/{{rule2Id}}`, status: 204 },
    ],
  },
  {
    name: "07-purchasing",
    requests: [
      {
        ...O,
        name: "Create purchase order",
        method: "post",
        url: `${API}/purchase-orders`,
        json: {
          supplier_id: "{{supplierId}}",
          reference: "PO-BRUNO-1",
          lines: [{ variant_id: "{{variantId}}", ordered_quantity: 10, unit_cost: "1.50" }],
        },
        post: [PARSE, 'bru.setVar("poId", body.id);'].join("\n"),
        status: 201,
      },
      {
        ...O,
        name: "List purchase orders",
        method: "get",
        url: `${API}/purchase-orders?status=draft&supplierId={{supplierId}}&limit=10`,
        status: 200,
        tests: T("list contains the created purchase order", [
          TBODY,
          TITEMS,
          'expect(items.some((p) => p.id === bru.getVar("poId"))).to.equal(true);',
        ]),
      },
      { ...O, name: "Get purchase order", method: "get", url: `${API}/purchase-orders/{{poId}}`, status: 200 },
      { ...O, name: "Submit purchase order", method: "post", url: `${API}/purchase-orders/{{poId}}/submit`, status: 200 },
      {
        ...O,
        name: "Receive purchase order goods",
        method: "post",
        url: `${API}/purchase-orders/{{poId}}/receive`,
        pre: 'bru.setVar("receiveKey", "bruno-rc-" + Date.now());',
        headers: { "Idempotency-Key": "{{receiveKey}}" },
        json: { warehouse_id: "{{wh1Id}}", lines: [{ variant_id: "{{variantId}}", quantity: 4 }] },
        status: 201,
      },
      {
        ...O,
        name: "Create draft purchase order",
        method: "post",
        url: `${API}/purchase-orders`,
        json: {
          supplier_id: "{{supplierId}}",
          reference: "PO-BRUNO-2",
          lines: [{ variant_id: "{{variantId}}", ordered_quantity: 1, unit_cost: "1.60" }],
        },
        post: [PARSE, 'bru.setVar("po2Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "Cancel draft purchase order", method: "post", url: `${API}/purchase-orders/{{po2Id}}/cancel`, status: 200 },
    ],
  },
  {
    name: "08-sales",
    requests: [
      {
        ...O,
        name: "Create sales order",
        method: "post",
        url: `${API}/sales-orders`,
        json: {
          customer_id: "{{customerId}}",
          reference: "SO-BRUNO-1",
          lines: [{ variant_id: "{{variantId}}", ordered_quantity: 5, unit_price: "2.50" }],
        },
        post: [PARSE, 'bru.setVar("soId", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "List sales orders", method: "get", url: `${API}/sales-orders?status=draft&limit=10`, status: 200 },
      { ...O, name: "Get sales order", method: "get", url: `${API}/sales-orders/{{soId}}`, status: 200 },
      { ...O, name: "Confirm sales order", method: "post", url: `${API}/sales-orders/{{soId}}/confirm`, status: 200 },
      {
        ...O,
        name: "Fulfill sales order",
        method: "post",
        url: `${API}/sales-orders/{{soId}}/fulfill`,
        pre: 'bru.setVar("fulfillKey", "bruno-fl-" + Date.now());',
        headers: { "Idempotency-Key": "{{fulfillKey}}" },
        json: { warehouse_id: "{{wh1Id}}", lines: [{ variant_id: "{{variantId}}", quantity: 2 }] },
        status: 201,
      },
      {
        ...O,
        name: "Create draft sales order",
        method: "post",
        url: `${API}/sales-orders`,
        json: {
          customer_id: "{{customerId}}",
          reference: "SO-BRUNO-2",
          lines: [{ variant_id: "{{variantId}}", ordered_quantity: 1, unit_price: "2.60" }],
        },
        post: [PARSE, 'bru.setVar("so2Id", body.id);'].join("\n"),
        status: 201,
      },
      { ...O, name: "Cancel draft sales order", method: "post", url: `${API}/sales-orders/{{so2Id}}/cancel`, status: 200 },
    ],
  },
  {
    name: "09-analytics",
    requests: [
      { ...O, name: "Dashboard summary", method: "get", url: `${API}/dashboard/summary`, status: 200 },
      {
        ...O,
        name: "Stock movements analytics",
        method: "get",
        url: `${API}/analytics/stock-movements?warehouseId={{wh1Id}}`,
        status: 200,
        tests: T("warehouse trend aggregates this run's movements", [
          TBODY,
          "expect(b.granularity).to.equal(\"day\");",
          "expect(b.points.length).to.equal(14);",
          "const inbound = b.points.reduce((s, p) => s + Number(p.inbound), 0);",
          "const outbound = b.points.reduce((s, p) => s + Number(p.outbound), 0);",
          "expect(inbound).to.equal(104);",
          "expect(outbound).to.equal(12);",
        ]),
      },
      {
        ...O,
        name: "Low stock report",
        method: "get",
        url: `${API}/analytics/low-stock?warehouseId={{wh1Id}}`,
        status: 200,
        tests: T("variant is below its reorder threshold", [
          TBODY,
          TITEMS,
          'expect(items.some((i) => i.variant_id === bru.getVar("variantId"))).to.equal(true);',
        ]),
      },
    ],
  },
  {
    name: "10-imports",
    requests: [
      {
        ...O,
        name: "Preview product import CSV",
        method: "post",
        url: `${API}/imports/products/preview`,
        multipart: "@file(./fixtures/import.csv)",
        post: [PARSE, 'bru.setVar("importJobId", body.job_id);'].join("\n"),
        status: 201,
        tests: T("the single CSV row is valid", [TBODY, "expect(b.counts.valid).to.equal(1);"]),
      },
      {
        ...O,
        name: "Commit product import",
        method: "post",
        url: `${API}/imports/products/commit`,
        json: { job_id: "{{importJobId}}" },
        status: 200,
      },
      { ...O, name: "List import jobs", method: "get", url: `${API}/imports?limit=10`, status: 200 },
      { ...O, name: "Get import job", method: "get", url: `${API}/imports/{{importJobId}}`, status: 200 },
    ],
  },
  {
    name: "11-audit",
    requests: [
      {
        ...O,
        name: "List audit logs",
        method: "get",
        url: `${API}/audit-logs?limit=20`,
        status: 200,
        tests: T("audit trail has entries", [TBODY, TITEMS, "expect(items.length).to.be.at.least(1);"]),
      },
      { ...O, name: "Filter audit logs by action", method: "get", url: `${API}/audit-logs?action=category.created&limit=10`, status: 200 },
    ],
  },
  {
    name: "12-admin",
    requests: [
      {
        ...O,
        name: "Admin list organizations (tenant token forbidden)",
        method: "get",
        url: `${API}/admin/organizations`,
        status: 403,
      },
      {
        ...O,
        name: "Admin suspend (tenant token forbidden)",
        method: "post",
        url: `${API}/admin/organizations/{{orgId}}/suspend`,
        status: 403,
      },
      {
        ...O,
        name: "Admin reactivate (tenant token forbidden)",
        method: "post",
        url: `${API}/admin/organizations/{{orgId}}/reactivate`,
        status: 403,
      },
    ],
  },
  {
    name: "90-errors",
    requests: [
      { name: "401 without token", method: "get", url: `${API}/products`, status: 401 },
      {
        name: "401 wrong password",
        method: "post",
        url: `${API}/auth/login`,
        pre: 'bru.setVar("wrongEmail", "bruno-wrong-" + Date.now() + "@example.com");',
        json: { email: "{{wrongEmail}}", password: "WrongPassword123" },
        status: 401,
      },
      {
        name: "403 viewer cannot write catalog",
        method: "post",
        url: `${API}/categories`,
        tokenVar: "viewerToken",
        org: true,
        json: { name: "Denied Category" },
        status: 403,
      },
      {
        name: "400 missing organization context",
        method: "get",
        url: `${API}/products`,
        tokenVar: "ownerToken",
        status: 400,
      },
      {
        ...O,
        name: "404 unknown product",
        method: "get",
        url: `${API}/products/00000000-0000-0000-0000-000000000000`,
        status: 404,
      },
      {
        ...O,
        name: "409 duplicate SKU",
        method: "post",
        url: `${API}/products/{{productId}}/variants`,
        json: { sku: "{{sku}}", unit_id: "{{unitId}}", cost_price: "1.00", sale_price: "2.00" },
        status: 409,
      },
      {
        name: "409 duplicate registration",
        method: "post",
        url: `${API}/auth/register`,
        json: { email: "{{ownerEmail}}", password: "{{ownerPassword}}" },
        status: 409,
      },
      {
        ...O,
        name: "409 idempotency key conflict",
        method: "post",
        url: `${API}/inventory/adjustments`,
        headers: { "Idempotency-Key": "{{adjustmentKey}}" },
        json: { reason: "conflicting replay", lines: [{ variant_id: "{{variantId}}", warehouse_id: "{{wh1Id}}", quantity: 50 }] },
        status: 409,
      },
      {
        ...O,
        name: "422 transfer within same warehouse",
        method: "post",
        url: `${API}/inventory/transfers`,
        pre: 'bru.setVar("badTransferKey", "bruno-bad-" + Date.now());',
        headers: { "Idempotency-Key": "{{badTransferKey}}" },
        json: {
          source_warehouse_id: "{{wh1Id}}",
          destination_warehouse_id: "{{wh1Id}}",
          lines: [{ variant_id: "{{variantId}}", quantity: 1 }],
        },
        status: 422,
      },
      {
        ...O,
        name: "422 validation error",
        method: "post",
        url: `${API}/categories`,
        json: { name: "" },
        status: 422,
      },
      {
        ...O,
        name: "422 unknown field (mass assignment)",
        method: "post",
        url: `${API}/categories`,
        json: { name: "Sneaky", organization_id: "00000000-0000-0000-0000-000000000000" },
        status: 422,
      },
      {
        ...O,
        name: "422 missing idempotency key",
        method: "post",
        url: `${API}/inventory/adjustments`,
        json: { reason: "no key", lines: [{ variant_id: "{{variantId}}", warehouse_id: "{{wh1Id}}", quantity: 1 }] },
        status: 422,
      },
    ],
  },
  {
    name: "91-rate-limit",
    requests: Array.from({ length: 11 }, (_, i) => ({
      name: i === 10 ? "Login attempt 11 (rate limited)" : `Login attempt ${i + 1}`,
      method: "post",
      url: `${API}/auth/login`,
      pre: i === 0 ? 'bru.setVar("rlEmail", "bruno-rl-" + Date.now() + "@example.com");' : undefined,
      json: { email: "{{rlEmail}}", password: "WrongPassword123" },
      status: i === 10 ? 429 : 401,
    })),
  },
  {
    name: "99-epilogue",
    requests: [
      {
        name: "Login owner again (fresh cookies)",
        method: "post",
        url: `${API}/auth/login`,
        json: { email: "{{ownerEmail}}", password: "{{ownerPassword}}" },
        post: CSRF,
        status: 200,
      },
      {
        ...O,
        name: "Remove viewer member",
        method: "delete",
        url: `${API}/organizations/{{orgId}}/members/{{viewerUserId}}`,
        status: 204,
      },
      {
        ...O,
        name: "409 cannot remove last owner",
        method: "delete",
        url: `${API}/organizations/{{orgId}}/members/{{ownerUserId}}`,
        status: 409,
      },
      {
        name: "Logout",
        method: "post",
        url: `${API}/auth/logout`,
        headers: { "X-CSRF-Token": "{{csrfToken}}" },
        status: 204,
      },
    ],
  },
];

// ---------------------------------------------------------------------------
// Writer
// ---------------------------------------------------------------------------
function main() {
  writeFileSync(
    join(ROOT, "bruno.json"),
    JSON.stringify({ version: "1", name: "InventoryOS API", type: "collection", ignore: ["node_modules", ".git"] }, null, 2) + "\n",
  );
  mkdirSync(join(ROOT, "environments"), { recursive: true });
  writeFileSync(
    join(ROOT, "environments", "dev.bru"),
    [
      "vars {",
      "  baseUrl: http://127.0.0.1:8000",
      "  ownerPassword: BrunoPass123",
      "  viewerPassword: BrunoViewer123",
      "}",
      "",
    ].join("\n"),
  );
  mkdirSync(join(ROOT, "fixtures"), { recursive: true });
  writeFileSync(
    join(ROOT, "fixtures", "import.csv"),
    [
      "sku,product_name,category_path,unit_code,cost_price,sale_price,attr:brand",
      "BRUNO-IMPORT-WIDGET,Bruno Imported Widget,Bruno Root,pcs,1.10,2.20,BrunoWorks",
      "",
    ].join("\n"),
  );

  let total = 0;
  for (const folder of folders) {
    const dir = join(ROOT, folder.name);
    rmSync(dir, { recursive: true, force: true });
    mkdirSync(dir, { recursive: true });
    folder.requests.forEach((spec, i) => {
      const seq = i + 1;
      const prefix = String(seq).padStart(2, "0");
      const slug = spec.name
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-|-$/g, "");
      const file = `${prefix}-${slug}.bru`;
      writeFileSync(join(dir, file), render({ ...spec, seq }));
      total += 1;
    });
  }
  console.log(`Generated ${total} requests across ${folders.length} folders.`);
}

main();