/**
 * Final acceptance scenario (tasks.md §7.7 / AGENTS.md §11).
 *
 * Run modes:
 *   node scripts/acceptance.cjs            — full scenario (run 1: build data)
 *   node scripts/acceptance.cjs verify     — re-login and re-verify the
 *                                             dashboards/stock after a safe
 *                                             container restart
 *
 * Scenario: two independent vendors register, build different
 * category/attribute structures, add the SAME SKU independently, receive
 * stock (adjustment + purchase-order receipt), sell stock (sales-order
 * fulfillment), and view isolated dashboards. Cross-tenant reads must 404.
 * Every step prints an evidence line; the run exits non-zero on any
 * assertion failure.
 */
const fs = require("node:fs");

const BASE = process.env.ACCEPT_BASE || "http://127.0.0.1:8000/api/v1";
const STATE_FILE = ".acceptance-state.json";
const SKU = "ACCEPT-WIDGET-1";

let failures = 0;
function check(label, ok, detail) {
  const mark = ok ? "PASS" : "FAIL";
  if (!ok) failures++;
  console.log(`  [${mark}] ${label}${detail === undefined ? "" : " — " + detail}`);
}

async function api(method, path, { token, org, body, headers = {} } = {}) {
  const h = { ...headers };
  if (token) h.Authorization = `Bearer ${token}`;
  if (org) h["X-Organization-Id"] = org;
  if (body !== undefined) h["Content-Type"] = "application/json";
  const res = await fetch(BASE + path, {
    method,
    headers: h,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    /* non-JSON body */
  }
  return { status: res.status, json, text };
}

async function expectStatus(label, want, got, detail) {
  check(label, want === got, `${got} (want ${want})${detail ? "; " + detail : ""}`);
  return got === want;
}

async function registerVendor(tag) {
  const email = `accept-${tag}-${Date.now()}@example.com`;
  const password = "AcceptPass123";
  const reg = await api("POST", "/auth/register", { body: { email, password, full_name: `Vendor ${tag}` } });
  await expectStatus(`register vendor ${tag}`, 201, reg.status, reg.text.slice(0, 120));
  const org = await api("POST", "/organizations", {
    token: reg.json.access_token,
    body: {
      name: `Acceptance ${tag} Trading`,
      currency: tag === "A" ? "USD" : "EUR",
      timezone: tag === "A" ? "UTC" : "Europe/Berlin",
    },
  });
  await expectStatus(`create organization ${tag}`, 201, org.status, org.text.slice(0, 120));
  return { email, password, token: reg.json.access_token, orgId: org.json.id };
}

async function buildCatalog(v, tag) {
  // Different category structures per vendor (spec §5.1 acceptance).
  const rootName = tag === "A" ? "Apparel" : "Electronics";
  const childName = tag === "A" ? "Shirts" : "Accessories";
  const root = await api("POST", "/categories", { token: v.token, org: v.orgId, body: { name: rootName } });
  await expectStatus(`vendor ${tag} root category`, 201, root.status);
  const child = await api("POST", "/categories", {
    token: v.token,
    org: v.orgId,
    body: { name: childName, parent_id: root.json.id },
  });
  await expectStatus(`vendor ${tag} child category`, 201, child.status);
  // Different attribute structures.
  const attr = await api("POST", "/attribute-definitions", {
    token: v.token,
    org: v.orgId,
    body: {
      category_id: child.json.id,
      key: tag === "A" ? "material" : "wattage",
      label: tag === "A" ? "Material" : "Wattage",
      data_type: tag === "A" ? "text" : "number",
      required: false,
    },
  });
  await expectStatus(`vendor ${tag} attribute definition`, 201, attr.status);
  const unit = await api("POST", "/units", {
    token: v.token,
    org: v.orgId,
    body: { code: "pcs", name: "Pieces", precision: 0 },
  });
  await expectStatus(`vendor ${tag} unit`, 201, unit.status);
  // The SAME SKU added independently by both tenants.
  const product = await api("POST", "/products", {
    token: v.token,
    org: v.orgId,
    body: {
      name: `Widget ${tag}`,
      category_id: child.json.id,
      attributes: tag === "A" ? { material: "cotton" } : { wattage: 5 },
      variants: [{ sku: SKU, unit_id: unit.json.id, cost_price: "2.0000", sale_price: "4.0000" }],
    },
  });
  await expectStatus(`vendor ${tag} product with shared SKU ${SKU}`, 201, product.status);
  const wh = await api("POST", "/warehouses", { token: v.token, org: v.orgId, body: { code: "MAIN", name: "Main" } });
  await expectStatus(`vendor ${tag} warehouse`, 201, wh.status);
  return { productId: product.json.id, variantId: product.json.variants[0].id, warehouseId: wh.json.id };
}

async function receiveStock(v, c, tag) {
  const adj = await api("POST", "/inventory/adjustments", {
    token: v.token,
    org: v.orgId,
    headers: { "Idempotency-Key": `accept-${tag}-open-${Date.now()}` },
    body: { reason: "opening stock", lines: [{ variant_id: c.variantId, warehouse_id: c.warehouseId, quantity: 100 }] },
  });
  await expectStatus(`vendor ${tag} opening adjustment (+100)`, 201, adj.status, adj.text.slice(0, 160));
  const supplier = await api("POST", "/suppliers", { token: v.token, org: v.orgId, body: { name: `Supplier ${tag}` } });
  await expectStatus(`vendor ${tag} supplier`, 201, supplier.status);
  const po = await api("POST", "/purchase-orders", {
    token: v.token,
    org: v.orgId,
    body: {
      supplier_id: supplier.json.id,
      reference: `ACCEPT-PO-${tag}`,
      lines: [{ variant_id: c.variantId, ordered_quantity: 20, unit_cost: "2.0000" }],
    },
  });
  await expectStatus(`vendor ${tag} purchase order (20)`, 201, po.status);
  const submit = await api("POST", `/purchase-orders/${po.json.id}/submit`, { token: v.token, org: v.orgId });
  await expectStatus(`vendor ${tag} PO submit`, 200, submit.status);
  const receipt = await api("POST", `/purchase-orders/${po.json.id}/receive`, {
    token: v.token,
    org: v.orgId,
    headers: { "Idempotency-Key": `accept-${tag}-rc-${Date.now()}` },
    body: { warehouse_id: c.warehouseId, lines: [{ variant_id: c.variantId, quantity: 20 }] },
  });
  await expectStatus(`vendor ${tag} PO receive (+20)`, 201, receipt.status, receipt.text.slice(0, 160));
}

async function sellStock(v, c, tag, qty) {
  const customer = await api("POST", "/customers", { token: v.token, org: v.orgId, body: { name: `Customer ${tag}` } });
  await expectStatus(`vendor ${tag} customer`, 201, customer.status);
  const so = await api("POST", "/sales-orders", {
    token: v.token,
    org: v.orgId,
    body: {
      customer_id: customer.json.id,
      reference: `ACCEPT-SO-${tag}`,
      lines: [{ variant_id: c.variantId, ordered_quantity: qty, unit_price: "4.0000" }],
    },
  });
  await expectStatus(`vendor ${tag} sales order (${qty})`, 201, so.status);
  const confirm = await api("POST", `/sales-orders/${so.json.id}/confirm`, { token: v.token, org: v.orgId });
  await expectStatus(`vendor ${tag} SO confirm`, 200, confirm.status);
  const fulfill = await api("POST", `/sales-orders/${so.json.id}/fulfill`, {
    token: v.token,
    org: v.orgId,
    headers: { "Idempotency-Key": `accept-${tag}-ff-${Date.now()}` },
    body: { warehouse_id: c.warehouseId, lines: [{ variant_id: c.variantId, quantity: qty }] },
  });
  await expectStatus(`vendor ${tag} SO fulfill (-${qty})`, 201, fulfill.status, fulfill.text.slice(0, 160));
}

async function login(email, password) {
  const res = await api("POST", "/auth/login", { body: { email, password } });
  return res.json.access_token;
}

async function dashboard(v) {
  const res = await api("GET", "/dashboard/summary", { token: v.token, org: v.orgId });
  return { status: res.status, json: res.json };
}

function summarizeDash(d) {
  if (!d.json) return "<no body>";
  const s = d.json;
  return JSON.stringify({
    total_active_skus: s.total_active_skus,
    on_hand_by_unit: s.on_hand_by_unit,
    low_stock_count: s.low_stock_count,
    out_of_stock_count: s.out_of_stock_count,
  });
}

function dashTotalOnHand(dash) {
  return (dash.on_hand_by_unit || []).reduce((acc, u) => acc + Number(u.total_on_hand), 0);
}

async function verifyStock(v, c, tag, expectedOnHand) {
  const levels = await api("GET", "/inventory/levels?limit=100", { token: v.token, org: v.orgId });
  const row = (levels.json.items || []).find((i) => i.variant_id === c.variantId);
  const onHand = row ? Number(row.on_hand) : null;
  check(`vendor ${tag} on_hand == ${expectedOnHand}`, onHand === expectedOnHand, `got ${onHand}`);
}

async function main() {
  const mode = process.argv[2] || "full";
  if (mode === "verify") {
    const state = JSON.parse(fs.readFileSync(STATE_FILE, "utf8"));
    console.log("== post-restart verification ==");
    for (const tag of ["A", "B"]) {
      const v = state[tag];
      v.token = await login(v.email, v.password);
      const me = await api("GET", "/auth/me", { token: v.token });
      check(
        `vendor ${tag} re-login after restart`,
        me.status === 200 && (me.json.user?.email || "").toLowerCase() === v.email.toLowerCase(),
        `me: ${me.status}, email: ${me.json.user?.email}`,
      );
      const d = await dashboard(v);
      check(`vendor ${tag} dashboard reachable after restart`, d.status === 200);
      const before = JSON.stringify(v.dash);
      const after = JSON.stringify(JSON.parse(summarizeDash(d)));
      check(`vendor ${tag} dashboard identical after restart`, before === after, `${after} (was ${before})`);
      await verifyStock(v, v.catalog, tag, v.expectedOnHand);
    }
    const cross = await api("GET", `/products/${state.B.catalog.productId}`, {
      token: state.A.token,
      org: state.A.orgId,
    });
    await expectStatus("cross-tenant read still 404 after restart", 404, cross.status);
  } else {
    console.log(`== acceptance scenario (base ${BASE}) ==`);
    const A = await registerVendor("A");
    const B = await registerVendor("B");
    console.log(`  vendor A org ${A.orgId} | vendor B org ${B.orgId} | shared SKU ${SKU}`);

    A.catalog = await buildCatalog(A, "A");
    B.catalog = await buildCatalog(B, "B");
    console.log(`  different structures: A=Apparel>Shirts+material(text) B=Electronics>Accessories+wattage(number)`);

    await receiveStock(A, A.catalog, "A");
    await receiveStock(B, B.catalog, "B");
    await sellStock(A, A.catalog, "A", 30);
    await sellStock(B, B.catalog, "B", 10);

    // 100 opening + 20 received - sold
    A.expectedOnHand = 90;
    B.expectedOnHand = 110;
    await verifyStock(A, A.catalog, "A", A.expectedOnHand);
    await verifyStock(B, B.catalog, "B", B.expectedOnHand);

    console.log("== isolated dashboards ==");
    const dA = await dashboard(A);
    const dB = await dashboard(B);
    check("vendor A dashboard 200", dA.status === 200);
    check("vendor B dashboard 200", dB.status === 200);
    A.dash = JSON.parse(summarizeDash(dA));
    B.dash = JSON.parse(summarizeDash(dB));
    console.log(`  A: ${JSON.stringify(A.dash)}`);
    console.log(`  B: ${JSON.stringify(B.dash)}`);
    check(
      "dashboards reflect only own tenant (A on_hand 90 vs B 110)",
      dashTotalOnHand(A.dash) === A.expectedOnHand && dashTotalOnHand(B.dash) === B.expectedOnHand,
      `A total ${dashTotalOnHand(A.dash)} (want ${A.expectedOnHand}), ` +
        `B total ${dashTotalOnHand(B.dash)} (want ${B.expectedOnHand})`,
    );

    console.log("== cross-tenant isolation ==");
    const cross = await api("GET", `/products/${B.catalog.productId}`, { token: A.token, org: A.orgId });
    await expectStatus("A reading B's product id -> 404 (existence hidden)", 404, cross.status);
    const crossSku = await api("GET", `/products?q=${SKU}`, { token: A.token, org: A.orgId });
    const otherSkus = (crossSku.json.items || []).filter((p) => p.id !== A.catalog.productId);
    check(
      "A's product search does not leak B's identical SKU",
      otherSkus.length === 0,
      `items: ${crossSku.json.items?.length}`,
    );

    fs.writeFileSync(STATE_FILE, JSON.stringify({ A, B }, null, 2));
    console.log(`  state saved to ${STATE_FILE} (run 'node scripts/acceptance.cjs verify' after a restart)`);
  }

  console.log(failures === 0 ? "ACCEPTANCE: ALL CHECKS PASSED" : `ACCEPTANCE: ${failures} CHECK(S) FAILED`);
  process.exit(failures === 0 ? 0 : 1);
}

main().catch((err) => {
  console.error("script error:", err);
  process.exit(1);
});