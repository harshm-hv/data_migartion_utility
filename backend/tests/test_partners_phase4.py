"""Phase 4 tests for two-pass partner runner and /imports route dispatch."""

import csv
import io
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.odoo.client import OdooClient
from app.routes.health import get_odoo_client


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "APP_ENV": "test",
        "UPLOAD_DIR": tmp_path / "uploads",
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test_partner_p4.db').as_posix()}",
        "ODOO_URL": "http://localhost:8069",
        "ODOO_DB": "odoo19_test",
        "ODOO_API_KEY": "test-key",
        "IMPORT_BATCH_SIZE": 2,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class MockOdooPartnerExecState:
    """Mock Odoo 19 JSON-2 server supporting two-pass res.partner create/write."""

    def __init__(self, partners: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.create_order: list[tuple[int, str, bool]] = []
        self.companies = [{"id": 1, "name": "Company One", "currency_id": [1, "USD"]}]
        self.countries = [{"id": 104, "name": "India", "code": "IN"}]
        self.states = [
            {"id": 594, "name": "Maharashtra", "code": "MH", "country_id": [104, "India"]},
        ]
        self.tags = [{"id": 10, "name": "VIP", "parent_id": False, "active": True}]
        self.partners: list[dict[str, Any]] = list(partners or [])
        self.next_id = 800
        self.fail_create_vats: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        model, method = parts[2], parts[3]
        body = json.loads(request.content.decode("utf-8"))
        self.calls.append((model, method, body))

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
            domain = body.get("domain", [])
            if ["is_company", "=", True] in domain:
                return httpx.Response(200, json=[p for p in self.partners if p.get("is_company")])
            return httpx.Response(200, json=self.partners)
        if model == "res.partner" and method == "create":
            vals = body["vals_list"][0]
            if vals.get("vat") in self.fail_create_vats:
                return httpx.Response(400, json={"message": f"Simulated Odoo error for {vals.get('vat')}"})
            self.next_id += 1
            rec = {"id": self.next_id, **vals}
            self.partners.append(rec)
            self.create_order.append((self.next_id, str(vals.get("name")), bool(vals.get("is_company"))))
            return httpx.Response(200, json=[self.next_id])
        if model == "res.partner" and method == "write":
            pid = body["ids"][0]
            vals = body["vals"]
            for p in self.partners:
                if p["id"] == pid:
                    p.update(vals)
            return httpx.Response(200, json=True)
        return httpx.Response(404, json={"message": f"Unhandled {model}.{method}"})


def test_two_pass_company_first_parent_linking_and_full_route_lifecycle(tmp_path: Path) -> None:
    # Child row appears BEFORE Parent Company row in the CSV to prove Pass 1 runs first!
    csv_text = (
        "Contact Name,Company Type,Role,Email,Phone,VAT,Country,State,Tags,Parent Company\n"
        "Alice Contact,Person,Customer,alice@acme.test,+91-9876543210,VAT-CHILD,IN,Maharashtra,VIP,Acme Parent Co\n"
        "Acme Parent Co,Company,Both,info@acme.test,+91-2240001000,VAT-PARENT,IN,Maharashtra,VIP,\n"
        "Updated Vendor,Company,Vendor,,,VAT-UPD,IN,Maharashtra,,\n"
        "Shared Contact,Person,Contact,shared@global.test,,VAT-SHARED,IN,,,\n"
        "Other Co Contact,Person,Contact,other@co2.test,,VAT-OTHER,IN,,,\n"
        "Odoo Fail Contact,Person,Customer,fail@test.com,,VAT-FAIL,IN,,,\n"
        ",Person,Customer,noname@test.com,,VAT-NONAME,IN,,,\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooPartnerExecState(
        partners=[
            {
                "id": 201,
                "name": "Old Vendor Name",
                "is_company": True,
                "vat": "VAT-UPD",
                "email": "keep@vendor.test",
                "phone": "+91-1111111111",
                "company_id": [1, "Company One"],
            },
            {
                "id": 202,
                "name": "Shared Global",
                "is_company": False,
                "vat": "VAT-SHARED",
                "company_id": False,
            },
            {
                "id": 203,
                "name": "Company Two Contact",
                "is_company": False,
                "vat": "VAT-OTHER",
                "company_id": [2, "Company Two"],
            },
        ]
    )
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        # 1. Upload contacts CSV
        up = client.post(
            "/imports/upload",
            data={"company_id": "1", "data_type": "contacts", "contact_role": "customer"},
            files={"file": ("contacts.csv", csv_text.encode("utf-8"), "text/csv")},
        )
        assert up.status_code == 201
        job = up.json()
        assert job["data_type"] == "contacts"
        assert job["contact_role"] == "customer"
        job_id = job["id"]

        # 2. Confirm mapping
        conf = client.put(
            f"/imports/{job_id}/mapping",
            json={"mapping": job["mapping"]["suggested_mapping"]},
        )
        assert conf.status_code == 200
        assert conf.json()["mapping"]["confirmed"] is True

        # 3. Validate against Odoo
        val = client.post(f"/imports/{job_id}/validate")
        assert val.status_code == 200
        assert val.json()["status"] == "validation_failed"  # missing name row

        # 4. Dry Run
        dry = client.post(f"/imports/{job_id}/dry-run")
        assert dry.status_code == 200
        dry_body = dry.json()
        assert dry_body["create_count"] == 3  # Alice, Acme Parent Co, Odoo Fail Contact
        assert dry_body["update_count"] == 1  # Updated Vendor
        assert dry_body["skip_count"] == 2    # Shared + Other Co
        assert dry_body["error_count"] == 1   # Missing name

        # 5. Run requires explicit confirm=true
        no_conf = client.post(f"/imports/{job_id}/run", json={"confirm": False})
        assert no_conf.status_code == 400

        state.fail_create_vats.add("VAT-FAIL")
        state.calls.clear()
        run_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert run_resp.status_code == 200
        report = run_resp.json()
        assert report["status"] == "partially_completed"
        assert report["total_rows"] == 7
        assert report["created_count"] == 2   # Acme Parent Co + Alice Contact
        assert report["updated_count"] == 1   # Updated Vendor
        assert report["skipped_count"] == 3   # Shared + Other Co + Missing name
        assert report["failed_count"] == 1    # VAT-FAIL

        # Verify Pass 1 (Acme Parent Co, is_company=True) was created BEFORE Pass 2 (Alice Contact)
        assert state.create_order[0][1] == "Acme Parent Co"
        assert state.create_order[0][2] is True
        assert state.create_order[1][1] == "Alice Contact"
        assert state.create_order[1][2] is False

        parent_id_created = state.create_order[0][0]
        alice_rec = next(p for p in state.partners if p.get("name") == "Alice Contact")
        assert alice_rec["parent_id"] == parent_id_created

        # Verify blank email & phone on Updated Vendor were preserved
        vendor_rec = next(p for p in state.partners if p["id"] == 201)
        assert vendor_rec["name"] == "Updated Vendor"
        assert vendor_rec["email"] == "keep@vendor.test"
        assert vendor_rec["phone"] == "+91-1111111111"

        # Verify error CSV includes skipped & failed rows
        csv_resp = client.get(f"/imports/{job_id}/errors.csv")
        assert csv_resp.status_code == 200
        csv_rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert len(csv_rows) == 5  # header + 3 skipped + 1 failed

        # Verify GET /imports history & GET /imports/{id}
        detail = client.get(f"/imports/{job_id}").json()
        assert detail["data_type"] == "contacts"
        assert detail["contact_role"] == "customer"
        history = client.get("/imports").json()
        assert history["items"][0]["id"] == job_id
        assert history["items"][0]["data_type"] == "contacts"
