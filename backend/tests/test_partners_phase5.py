"""Phase 5 tests: case-insensitive VAT/Email matching, route guards, and dry-run messages."""

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.importer.parser import ParsedRow
from app.importer.partners import execute_partner_import, run_partner_dry_run
from app.main import create_app
from app.odoo.client import OdooClient
from app.routes.health import get_odoo_client


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        APP_ENV="test",
        UPLOAD_DIR=tmp_path / "uploads",
        DATABASE_URL=f"sqlite:///{(tmp_path / 'test_partner_p5.db').as_posix()}",
        ODOO_URL="http://localhost:8069",
        ODOO_DB="odoo19_test",
        ODOO_API_KEY="test-key",
    )


def _eval_domain_clause(record: dict[str, Any], clause: list[Any]) -> bool:
    field, op, val = clause
    rec_val = record.get(field)
    if op == "=":
        return rec_val == val
    if op == "in":
        return rec_val in val
    if op == "=ilike":
        return isinstance(rec_val, str) and isinstance(val, str) and rec_val.lower() == val.lower()
    return False


def _filter_by_domain(records: list[dict[str, Any]], domain: list[Any]) -> list[dict[str, Any]]:
    if not domain:
        return records
    # Support polish-notation '|' OR clauses or simple AND leaf list
    if domain[0] == "|":
        leaves = [c for c in domain if isinstance(c, list)]
        return [r for r in records if any(_eval_domain_clause(r, c) for c in leaves)]
    return [r for r in records if all(_eval_domain_clause(r, c) for c in domain if isinstance(c, list))]


class CaseSensitiveMockOdoo:
    """Mock Odoo 19 server that strictly enforces `=ilike` vs `in` domain semantics."""

    def __init__(self, partners: list[dict[str, Any]]) -> None:
        self.partners = list(partners)
        self.companies = [{"id": 1, "name": "Company One", "currency_id": [1, "USD"]}]
        self.countries = [{"id": 104, "name": "India", "code": "IN"}]
        self.states: list[dict[str, Any]] = []
        self.tags: list[dict[str, Any]] = []
        self.next_id = 900

    def handler(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        model, method = parts[2], parts[3]
        body = json.loads(request.content.decode("utf-8"))

        if model == "res.company" and method == "search_read":
            return httpx.Response(200, json=self.companies)
        if model == "res.country" and method == "search_read":
            return httpx.Response(200, json=self.countries)
        if model == "res.country.state" and method == "search_read":
            return httpx.Response(200, json=self.states)
        if model == "res.partner.category" and method == "search_read":
            return httpx.Response(200, json=self.tags)
        if model == "res.partner" and method == "fields_get":
            return httpx.Response(
                200,
                json={
                    "customer_rank": {"string": "Customer Rank", "type": "integer", "readonly": False},
                    "supplier_rank": {"string": "Supplier Rank", "type": "integer", "readonly": False},
                },
            )
        if model == "res.partner" and method == "search_read":
            matched = _filter_by_domain(self.partners, body.get("domain", []))
            return httpx.Response(200, json=matched)
        if model == "res.partner" and method == "create":
            vals = body["vals_list"][0]
            self.next_id += 1
            self.partners.append({"id": self.next_id, **vals})
            return httpx.Response(200, json=[self.next_id])
        if model == "res.partner" and method == "write":
            pid = body["ids"][0]
            vals = body["vals"]
            for p in self.partners:
                if p["id"] == pid:
                    p.update(vals)
            return httpx.Response(200, json=True)
        return httpx.Response(404, json={"message": f"Unhandled {model}.{method}"})


def test_case_insensitive_email_vat_and_priority_matching() -> None:
    state = CaseSensitiveMockOdoo(
        partners=[
            {
                "id": 10,
                "name": "Acme Email Co",
                "is_company": True,
                "email": "Sales@Acme.com",
                "vat": None,
                "ref": None,
                "company_id": [1, "Company One"],
            },
            {
                "id": 11,
                "name": "VAT Priority Co",
                "is_company": True,
                "email": "other@vatco.test",
                "vat": "VAT-ABC-123",
                "ref": "REF-11",
                "company_id": [1, "Company One"],
            },
            {
                "id": 12,
                "name": "Ref Match Co",
                "is_company": True,
                "email": "ref12@co.test",
                "vat": None,
                "ref": "REF-12",
                "company_id": [1, "Company One"],
            },
        ]
    )
    client = OdooClient("http://localhost:8069", "db", "key", transport=httpx.MockTransport(state.handler))
    mapping = {"Name": "name", "Email": "email", "VAT": "vat", "Ref": "ref"}

    rows = [
        # Lowercase email matches Sales@Acme.com (ID 10)
        ParsedRow(row_number=2, data={"Name": "Acme Updated", "Email": "sales@acme.com", "VAT": None, "Ref": None}),
        # Lowercase VAT matches VAT-ABC-123 (ID 11) even though email points elsewhere
        ParsedRow(row_number=3, data={"Name": "VAT Updated", "Email": "unmatched@co.test", "VAT": "vat-abc-123", "Ref": "REF-OTHER"}),
        # Unmatched VAT falls through to Ref -> matches ID 12 even though email differs
        ParsedRow(row_number=4, data={"Name": "Ref Updated", "Email": "x@y.com", "VAT": "VAT-NEW", "Ref": "REF-12"}),
    ]

    dry = run_partner_dry_run(rows, mapping, company_id=1, odoo_client=client)
    assert dry.update_count == 3
    by_row = {i.row_number: i for i in dry.items}
    assert by_row[2].matched_odoo_id == 10
    assert by_row[3].matched_odoo_id == 11  # VAT priority beat Ref & Email
    assert by_row[4].matched_odoo_id == 12  # Ref priority beat Email

    res = execute_partner_import(rows, mapping, company_id=1, odoo_client=client)
    assert res.status == "completed"
    assert res.updated_count == 3
    assert res.created_count == 0


def test_product_only_mapping_routes_reject_contacts_jobs(tmp_path: Path) -> None:
    csv_text = "Contact Name,Email\nAlice,alice@example.com\n"
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        up = client.post(
            "/imports/upload",
            data={"company_id": "1", "data_type": "contacts"},
            files={"file": ("contacts.csv", csv_text.encode("utf-8"), "text/csv")},
        )
        assert up.status_code == 201
        job_id = up.json()["id"]

        for method, path, payload in (
            ("GET", f"/imports/{job_id}/uom-mappings", None),
            ("PUT", f"/imports/{job_id}/uom-mappings", {"mappings": [], "confirm": True}),
            ("GET", f"/imports/{job_id}/category-mappings", None),
            ("PUT", f"/imports/{job_id}/category-mappings", {"mappings": [], "confirm": True}),
        ):
            resp = (
                client.get(path)
                if method == "GET"
                else client.put(path, json=payload)
            )
            assert resp.status_code == 400
            assert "only supported for 'products'" in resp.json()["detail"]


def test_dry_run_all_five_actions_have_clear_messages(tmp_path: Path) -> None:
    csv_text = (
        "Contact Name,Company Type,Email,VAT\n"
        "New Co,Company,new@co.test,VAT-NEW\n"
        "Existing Co,Company,upd@co.test,VAT-UPD\n"
        "Shared Co,Person,shared@co.test,VAT-SHARED\n"
        "No Key Warning,Person,,\n"
        ",Person,bad@co.test,VAT-ERR\n"
    )
    settings = _make_settings(tmp_path)
    state = CaseSensitiveMockOdoo(
        partners=[
            {"id": 50, "name": "Old Co", "is_company": True, "vat": "VAT-UPD", "company_id": [1, "Co1"]},
            {"id": 51, "name": "Global", "is_company": False, "vat": "VAT-SHARED", "company_id": False},
        ]
    )
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        up = client.post(
            "/imports/upload",
            data={"company_id": "1", "data_type": "contacts"},
            files={"file": ("actions.csv", csv_text.encode("utf-8"), "text/csv")},
        ).json()
        job_id = up["id"]
        client.put(f"/imports/{job_id}/mapping", json={"mapping": up["mapping"]["suggested_mapping"]})
        client.post(f"/imports/{job_id}/validate")
        dry = client.post(f"/imports/{job_id}/dry-run").json()

        actions = [item["action"] for item in dry["items"]]
        assert actions == ["CREATE", "UPDATE", "SKIP", "WARNING", "ERROR"]
        assert all(bool(item["reason"].strip()) for item in dry["items"])
