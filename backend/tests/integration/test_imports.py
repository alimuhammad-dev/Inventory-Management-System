"""Phase 6.3 CSV import integration tests (tasks 6.3 verify).

Runs against the disposable real PostgreSQL test database as `inventoryos_app`
(RLS enforced at runtime). Covers:
- preview validates fully and persists only the job + row results (the
  catalog is untouched), with spreadsheet-style row numbers and per-row
  reasons
- mixed-file commit counts {created, updated, skipped, failed} (D3) with
  the atomic apply; audited import.committed
- commit-time re-validation: a SKU created after preview -> failed, never
  silently applied
- stale commit (already committed / rejected) -> 409 import_stale;
  unknown job -> 404 import_not_found
- file gates: non-CSV / executable / oversized bytes (413) / row limit
  (422) with the limit stated; rejected jobs remain queryable
- typed attr:<key> columns against category definitions; category paths
- update semantics (empty optional cells keep current values; imports
  never move a product between categories)
- permissions (imports.run: owner + inventory_manager only) and 401
- tenant isolation: job lists/details/commits never cross tenants
"""
import uuid

from fastapi.testclient import TestClient

AUTH = "/api/v1/auth"
ORG = "/api/v1/organizations"
IMPORTS = "/api/v1/imports"
PRODUCTS = "/api/v1/products"
ATTRS = "/api/v1/attribute-definitions"
AUDIT = "/api/v1/audit-logs"

CSV_HEADER = "sku,product_name,category_path,unit_code,cost_price,sale_price,barcode,description"


def register(api_client: TestClient, email: str):
    return api_client.post(f"{AUTH}/register", json={"email": email, "password": "GoodPass1234"})


def auth_headers(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def owner_with_org(api_client: TestClient, email: str, name: str):
    owner = register(api_client, email)
    headers = auth_headers(owner)
    response = api_client.post(ORG, json={"name": name, "currency": "USD", "timezone": "UTC"}, headers=headers)
    assert response.status_code == 201, response.text
    return headers, response.json()


def tenant_headers(headers: dict, org: dict) -> dict:
    return {**headers, "X-Organization-Id": org["id"]}


def invite_member(api_client: TestClient, owner_headers: dict, org: dict, email: str, role: str) -> dict:
    invitation = api_client.post(
        f"{ORG}/{org['id']}/invitations",
        json={"email": email, "role": role},
        headers=tenant_headers(owner_headers, org),
    )
    assert invitation.status_code == 201, invitation.text
    member = register(api_client, email)
    accepted = api_client.post(
        "/api/v1/invitations/accept", json={"token": invitation.json()["token"]}, headers=auth_headers(member)
    )
    assert accepted.status_code == 201, accepted.text
    return tenant_headers(auth_headers(member), org)


def make_category(api_client: TestClient, th: dict, name: str, parent_id: str | None = None) -> dict:
    payload = {"name": name}
    if parent_id is not None:
        payload["parent_id"] = parent_id
    response = api_client.post("/api/v1/categories", json=payload, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_unit(api_client: TestClient, th: dict, code: str) -> dict:
    response = api_client.post("/api/v1/units", json={"code": code, "name": code, "precision": 0}, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def make_product(
    api_client: TestClient,
    th: dict,
    category_id: str,
    unit_id: str,
    name: str,
    sku: str,
    cost: str,
    sale: str = "25.0000",
    description: str | None = None,
) -> dict:
    response = api_client.post(
        PRODUCTS,
        json={
            "category_id": category_id,
            "name": name,
            "description": description,
            "attributes": {},
            "variants": [{"sku": sku, "unit_id": unit_id, "cost_price": cost, "sale_price": sale}],
        },
        headers=th,
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_attr(api_client: TestClient, th: dict, category_id: str, key: str, data_type: str, required=False, options=None):
    payload = {
        "category_id": category_id,
        "key": key,
        "label": key.title(),
        "data_type": data_type,
        "required": required,
    }
    if options is not None:
        payload["options"] = options
    response = api_client.post(ATTRS, json=payload, headers=th)
    assert response.status_code == 201, response.text
    return response.json()


def csv_bytes(*rows: str) -> bytes:
    return ("\r\n".join(rows) + "\r\n").encode("utf-8")


def upload(api_client: TestClient, th: dict, filename: str, content: bytes):
    return api_client.post(
        f"{IMPORTS}/products/preview",
        files={"file": (filename, content, "text/csv")},
        headers=th,
    )


def import_org(api_client: TestClient, suffix: str):
    """Owner + org + 'Apparel' category + pcs unit, ready for imports."""
    headers, org = owner_with_org(api_client, f"imp-{suffix}@example.com", f"Import Org {suffix}")
    th = tenant_headers(headers, org)
    category = make_category(api_client, th, "Apparel")
    unit = make_unit(api_client, th, "pcs")
    return headers, org, category, unit


def test_preview_reports_rows_and_mutates_nothing(api_client: TestClient):
    headers, org, category, unit = import_org(api_client, "preview")
    th = tenant_headers(headers, org)
    make_product(api_client, th, category["id"], unit["id"], "Existing", "EXISTING-1", "10.0000")
    body = csv_bytes(
        CSV_HEADER,
        "NEW-1,New Widget,Apparel,pcs,5.00,9.99,BC-1,fresh",
        "EXISTING-1,Existing Renamed,Apparel,pcs,11.00,21.00,,",
        "NEW-1,Duplicate,Apparel,pcs,1.00,2.00,,",
        "NEW-2,Bad Category,Missing,pcs,1.00,2.00,,",
    )
    response = upload(api_client, th, "products.csv", body)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["filename"] == "products.csv"
    assert data["total_rows"] == 4
    assert data["counts"] == {"valid": 2, "invalid": 2}
    by_row = {row["row_number"]: row for row in data["rows"]}
    assert by_row[2]["status"] == "valid"
    assert by_row[2]["action"] == "create"
    assert by_row[3]["status"] == "valid"
    assert by_row[3]["action"] == "update"
    assert by_row[4]["status"] == "invalid"
    assert by_row[4]["errors"][0]["code"] == "duplicate_sku_in_file"
    assert by_row[5]["status"] == "invalid"
    assert by_row[5]["errors"][0]["code"] == "category_not_found"
    # Preview persists only the job — the catalog is untouched.
    products = api_client.get(PRODUCTS, headers=th).json()["items"]
    assert len(products) == 1
    assert products[0]["name"] == "Existing"
    detail = api_client.get(f"{IMPORTS}/{data['job_id']}", headers=th).json()
    assert detail["status"] == "validated"
    assert detail["counts"] == {"valid": 2, "invalid": 2}
    assert detail["actor_id"]
    assert len(detail["validation_results"]) == 4


def test_commit_counts_for_mixed_file(api_client: TestClient):
    headers, org, category, unit = import_org(api_client, "commit")
    th = tenant_headers(headers, org)
    make_product(api_client, th, category["id"], unit["id"], "Existing", "EXISTING-1", "10.0000", description="old desc")
    body = csv_bytes(
        CSV_HEADER,
        "NEW-1,New Widget,Apparel,pcs,5.00,9.99,BC-1,fresh",
        "EXISTING-1,Existing Renamed,Apparel,pcs,11.00,21.00,,",
        "NEW-1,Duplicate,Apparel,pcs,1.00,2.00,,",
        "NEW-2,Bad Category,Missing,pcs,1.00,2.00,,",
    )
    job_id = upload(api_client, th, "products.csv", body).json()["job_id"]
    commit = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": job_id}, headers=th)
    assert commit.status_code == 200, commit.text
    data = commit.json()
    assert data["counts"] == {"created": 1, "updated": 1, "skipped": 2, "failed": 0}
    assert data["job"]["status"] == "committed"
    assert data["job"]["committed_at"] is not None
    items = api_client.get(PRODUCTS, headers=th).json()["items"]
    by_name = {item["name"]: item for item in items}
    assert set(by_name) == {"New Widget", "Existing Renamed"}
    new_detail = api_client.get(f"{PRODUCTS}/{by_name['New Widget']['id']}", headers=th).json()
    assert new_detail["description"] == "fresh"
    (variant,) = new_detail["variants"]
    assert variant["sku"] == "NEW-1"
    assert variant["barcode"] == "BC-1"
    assert variant["cost_price"] == "5.0000"
    assert variant["sale_price"] == "9.9900"
    existing_detail = api_client.get(f"{PRODUCTS}/{by_name['Existing Renamed']['id']}", headers=th).json()
    assert existing_detail["description"] == "old desc"  # empty cell -> unchanged
    (variant,) = existing_detail["variants"]
    assert variant["cost_price"] == "11.0000"
    assert variant["sale_price"] == "21.0000"
    audit = api_client.get(AUDIT, headers=th).json()["items"]
    entry = next(item for item in audit if item["action"] == "import.committed")
    assert entry["entity_id"] == job_id


def test_commit_failed_when_sku_created_after_preview(api_client: TestClient):
    headers, org, category, unit = import_org(api_client, "revalidate")
    th = tenant_headers(headers, org)
    body = csv_bytes(CSV_HEADER, "NEW-1,New Widget,Apparel,pcs,5.00,9.99,,")
    job_id = upload(api_client, th, "products.csv", body).json()["job_id"]
    # The SKU appears in the catalog between preview and commit (D3).
    make_product(api_client, th, category["id"], unit["id"], "Race Winner", "NEW-1", "1.0000")
    commit = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": job_id}, headers=th)
    assert commit.status_code == 200, commit.text
    assert commit.json()["counts"] == {"created": 0, "updated": 0, "skipped": 0, "failed": 1}
    # The racing product is never silently overwritten.
    items = api_client.get(PRODUCTS, headers=th).json()["items"]
    assert len(items) == 1
    detail = api_client.get(f"{PRODUCTS}/{items[0]['id']}", headers=th).json()
    assert detail["name"] == "Race Winner"
    assert detail["variants"][0]["cost_price"] == "1.0000"


def test_stale_and_unknown_commit(api_client: TestClient):
    headers, org, _category, _unit = import_org(api_client, "stale")
    th = tenant_headers(headers, org)
    job_id = upload(api_client, th, "p.csv", csv_bytes(CSV_HEADER, "S-1,S,Apparel,pcs,1.00,2.00,,")).json()["job_id"]
    assert api_client.post(f"{IMPORTS}/products/commit", json={"job_id": job_id}, headers=th).status_code == 200
    stale = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": job_id}, headers=th)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "import_stale"
    # A rejected job can never be committed.
    upload(api_client, th, "p.txt", b"sku\nX")
    newest = api_client.get(IMPORTS, headers=th).json()["items"][0]
    assert newest["status"] == "rejected"
    rejected = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": newest["id"]}, headers=th)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "import_stale"
    # Unknown job ids.
    unknown = str(uuid.uuid4())
    missing_commit = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": unknown}, headers=th)
    assert missing_commit.status_code == 404
    assert missing_commit.json()["error"]["code"] == "import_not_found"
    assert api_client.get(f"{IMPORTS}/{unknown}", headers=th).status_code == 404


def test_file_gates(api_client: TestClient):
    headers, org, _category, _unit = import_org(api_client, "gates")
    th = tenant_headers(headers, org)
    # Non-CSV extension.
    response = upload(api_client, th, "products.txt", b"sku\nX")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_file_type"
    # Executable content.
    response = upload(api_client, th, "evil.csv", b"MZ\x90\x00\x03" + b"\x00" * 16)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_file_type"
    # Oversized bytes -> 413 with the limit stated.
    response = upload(api_client, th, "big.csv", b"a" * (5 * 1024 * 1024 + 1))
    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "file_too_large"
    assert "5 MB" in error["message"]
    # Row limit -> 422 with the limit stated.
    rows = [CSV_HEADER] + [f"SKU-{i},N,Apparel,pcs,1.00,2.00,," for i in range(5001)]
    response = upload(api_client, th, "many.csv", csv_bytes(*rows))
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "file_too_large"
    assert "5000" in error["message"]
    # Header gates.
    response = upload(api_client, th, "noheader.csv", csv_bytes("sku,product_name", "X,Y"))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_header"
    response = upload(api_client, th, "unknown.csv", csv_bytes(f"{CSV_HEADER},mystery", "X,Y,Apparel,pcs,1.00,2.00,,Z"))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_header"
    # Rejected jobs remain queryable.
    jobs = api_client.get(IMPORTS, headers=th).json()["items"]
    assert len(jobs) == 6
    assert {job["status"] for job in jobs} == {"rejected"}


def test_typed_attribute_columns(api_client: TestClient):
    headers, org, category, _unit = import_org(api_client, "attrs")
    th = tenant_headers(headers, org)
    make_attr(api_client, th, category["id"], "size", "text", required=True)
    make_attr(api_client, th, category["id"], "color", "single_select", options=["red", "blue"])
    make_attr(api_client, th, category["id"], "weight", "number")
    header = (
        "sku,product_name,category_path,unit_code,cost_price,sale_price,attr:size,attr:color,attr:weight,attr:unknown"
    )
    body = csv_bytes(
        header,
        "A-1,Widget A,Apparel,pcs,1.00,2.00,L,red,5.5,",
        "A-2,Widget B,Apparel,pcs,1.00,2.00,M,green,2,",
        "A-3,Widget C,Apparel,pcs,1.00,2.00,S,blue,abc,",
        "A-4,Widget D,Apparel,pcs,1.00,2.00,,red,1,",
        "A-5,Widget E,Apparel,pcs,1.00,2.00,XL,red,1,yes",
    )
    response = upload(api_client, th, "attrs.csv", body)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["counts"] == {"valid": 1, "invalid": 4}
    codes = {
        row["row_number"]: row["errors"][0]["code"] for row in data["rows"] if row["status"] == "invalid"
    }
    assert codes == {
        3: "invalid_attribute",  # color not in options
        4: "invalid_attribute",  # weight not a number
        5: "missing_required_attribute",  # size empty
        6: "unknown_attribute",  # attr:unknown column
    }
    commit = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": data["job_id"]}, headers=th)
    assert commit.status_code == 200, commit.text
    assert commit.json()["counts"] == {"created": 1, "updated": 0, "skipped": 4, "failed": 0}
    items = api_client.get(PRODUCTS, headers=th).json()["items"]
    assert items[0]["attributes"] == {"size": "L", "color": "red", "weight": 5.5}


def test_update_semantics(api_client: TestClient):
    headers, org, category, unit = import_org(api_client, "update")
    th = tenant_headers(headers, org)
    make_category(api_client, th, "Other")
    make_product(api_client, th, category["id"], unit["id"], "Old Name", "UPD-1", "10.0000", description="keep me")
    make_product(api_client, th, category["id"], unit["id"], "Second", "UPD-2", "10.0000")
    body = csv_bytes(
        CSV_HEADER,
        "UPD-1,New Name,Apparel,pcs,11.00,22.00,,",
        "UPD-2,Wrong Category,Other,pcs,1.00,2.00,,",
    )
    response = upload(api_client, th, "update.csv", body)
    assert response.status_code == 201, response.text
    data = response.json()
    by_row = {row["row_number"]: row for row in data["rows"]}
    assert by_row[2]["status"] == "valid"
    assert by_row[2]["action"] == "update"
    assert by_row[3]["errors"][0]["code"] == "category_mismatch"
    commit = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": data["job_id"]}, headers=th)
    assert commit.json()["counts"] == {"created": 0, "updated": 1, "skipped": 1, "failed": 0}
    items = api_client.get(PRODUCTS, headers=th).json()["items"]
    by_name = {item["name"]: item for item in items}
    assert set(by_name) == {"New Name", "Second"}
    detail = api_client.get(f"{PRODUCTS}/{by_name['New Name']['id']}", headers=th).json()
    assert detail["description"] == "keep me"  # empty cell -> unchanged
    (variant,) = detail["variants"]
    assert variant["cost_price"] == "11.0000"
    assert variant["sale_price"] == "22.0000"
    untouched = api_client.get(f"{PRODUCTS}/{by_name['Second']['id']}", headers=th).json()
    assert untouched["variants"][0]["cost_price"] == "10.0000"


def test_category_path_resolution(api_client: TestClient):
    headers, org, category, _unit = import_org(api_client, "paths")
    th = tenant_headers(headers, org)
    sweaters = make_category(api_client, th, "Sweaters", parent_id=category["id"])
    body = csv_bytes(
        CSV_HEADER,
        "P-1,Sweater,Apparel > Sweaters,pcs,1.00,2.00,,",
        "P-2,Bad Path,Apparel > Missing,pcs,1.00,2.00,,",
    )
    response = upload(api_client, th, "paths.csv", body)
    assert response.status_code == 201, response.text
    data = response.json()
    by_row = {row["row_number"]: row for row in data["rows"]}
    assert by_row[2]["status"] == "valid"
    assert by_row[3]["errors"][0]["code"] == "category_not_found"
    commit = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": data["job_id"]}, headers=th)
    assert commit.json()["counts"] == {"created": 1, "updated": 0, "skipped": 1, "failed": 0}
    items = api_client.get(PRODUCTS, headers=th).json()["items"]
    assert items[0]["category_id"] == sweaters["id"]


def test_permissions(api_client: TestClient):
    headers, org, _category, _unit = import_org(api_client, "perms")

    viewer = invite_member(api_client, headers, org, "imp-perms-viewer@example.com", "viewer")
    warehouse = invite_member(api_client, headers, org, "imp-perms-warehouse@example.com", "warehouse_staff")
    manager = invite_member(api_client, headers, org, "imp-perms-manager@example.com", "inventory_manager")
    body = csv_bytes(CSV_HEADER, "P-1,P,Apparel,pcs,1.00,2.00,,")
    assert upload(api_client, viewer, "p.csv", body).status_code == 403
    assert api_client.get(IMPORTS, headers=viewer).status_code == 403
    assert upload(api_client, warehouse, "p.csv", body).status_code == 403
    preview = upload(api_client, manager, "p.csv", body)
    assert preview.status_code == 201, preview.text
    commit = api_client.post(f"{IMPORTS}/products/commit", json={"job_id": preview.json()["job_id"]}, headers=manager)
    assert commit.status_code == 200, commit.text
    # Unauthenticated.
    assert api_client.get(IMPORTS).status_code == 401


def test_tenant_isolation(api_client: TestClient):
    headers_a, org_a, _cat_a, _unit_a = import_org(api_client, "iso-a")
    headers_b, org_b, _cat_b, _unit_b = import_org(api_client, "iso-b")
    th_a = tenant_headers(headers_a, org_a)
    th_b = tenant_headers(headers_b, org_b)
    job_id = upload(api_client, th_a, "p.csv", csv_bytes(CSV_HEADER, "ISO-1,P,Apparel,pcs,1.00,2.00,,")).json()["job_id"]
    # Tenant B sees no jobs and can neither read nor commit tenant A's job.
    assert api_client.get(IMPORTS, headers=th_b).json()["items"] == []
    assert api_client.get(f"{IMPORTS}/{job_id}", headers=th_b).status_code == 404
    assert api_client.post(f"{IMPORTS}/products/commit", json={"job_id": job_id}, headers=th_b).status_code == 404
    # Tenant A commits its own job; the product lands in tenant A only.
    assert api_client.post(f"{IMPORTS}/products/commit", json={"job_id": job_id}, headers=th_a).status_code == 200
    assert len(api_client.get(PRODUCTS, headers=th_b).json()["items"]) == 0
    assert len(api_client.get(PRODUCTS, headers=th_a).json()["items"]) == 1


def test_job_list_newest_first(api_client: TestClient):
    headers, org, _category, _unit = import_org(api_client, "list")
    th = tenant_headers(headers, org)
    first = upload(api_client, th, "first.csv", csv_bytes(CSV_HEADER, "L-1,L,Apparel,pcs,1.00,2.00,,")).json()
    second = upload(api_client, th, "second.csv", csv_bytes(CSV_HEADER, "L-2,L,Apparel,pcs,1.00,2.00,,")).json()
    page = api_client.get(IMPORTS, headers=th).json()
    assert page["total"] == 2
    assert [item["id"] for item in page["items"]] == [second["job_id"], first["job_id"]]
    assert page["items"][0]["filename"] == "second.csv"