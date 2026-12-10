"""Tests for Partial Import with Row-Level Error Handling and Warnings."""

import csv
import io
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.odoo.client import OdooClient
from backend.app.routes.health import get_odoo_client


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        APP_ENV="test",
        UPLOAD_DIR=tmp_path / "uploads",
        DATABASE_URL=f"sqlite:///{(tmp_path / 'test_partial.db').as_posix()}",
        ODOO_URL="http://localhost:8069",
        ODOO_DB="odoo19_test",
        ODOO_API_KEY="test-key",
    )


class MockOdooPartialState:
    """In-memory mock Odoo 19 server for partial import testing."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.companies = [{"id": 1, "name": "Company One", "currency_id": [1, "USD"]}]
        self.categories = [
            {"id": 4, "name": "Electronics", "complete_name": "Electronics", "parent_id": False},
        ]
        self.uoms = [
            {"id": 1, "name": "Units", "relative_uom_id": False, "relative_factor": 1.0},
        ]
        self.products: list[dict[str, Any]] = [
            {
                "id": 101,
                "name": "Existing Co1 Product",
                "default_code": "SKU-UPD",
                "company_id": [1, "Company One"],
                "product_variant_count": 1,
            },
            {
                "id": 102,
                "name": "Shared Product",
                "default_code": "SKU-SHARED",
                "company_id": False,
                "product_variant_count": 1,
            },
            {
                "id": 103,
                "name": "Other Co Product",
                "default_code": "SKU-OTHER",
                "company_id": [2, "Company Two"],
                "product_variant_count": 1,
            },
        ]
        self.next_id = 500
        self.fail_create_skus: set[str] = {"SKU-ODOO-FAIL"}

    def handler(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        model, method = parts[2], parts[3]
        body = json.loads(request.content.decode("utf-8"))
        self.calls.append((model, method, body))

        if model == "res.company" and method == "search_read":
            return httpx.Response(200, json=self.companies)
        if model == "product.category" and method == "search_read":
            return httpx.Response(200, json=self.categories)
        if model == "uom.uom" and method == "search_read":
            return httpx.Response(200, json=self.uoms)
        if model == "product.template" and method == "search_read":
            domain = body.get("domain", [])
            skus = set(domain[0][2]) if domain else set()
            matched = [p for p in self.products if p.get("default_code") in skus]
            return httpx.Response(200, json=matched)
        if model == "product.template" and method == "create":
            vals = body["vals_list"][0]
            sku = vals.get("default_code")
            if sku in self.fail_create_skus:
                return httpx.Response(400, json={"message": f"Odoo rejected SKU {sku}"})
            self.next_id += 1
            self.products.append({"id": self.next_id, "company_id": [1, "Company One"], **vals})
            return httpx.Response(200, json=[self.next_id])
        if model == "product.template" and method == "write":
            return httpx.Response(200, json=True)
        return httpx.Response(404, json={"message": f"Unhandled {model}.{method}"})


def test_partial_import_mixed_rows_warnings_failures_and_csv(tmp_path: Path) -> None:
    csv_text = (
        "Product Name,Internal Reference,Product Category,Sales Price,Cost,Unit of Measure\n"
        "Valid New,SKU-NEW,All / Electronics,30.0,15.0,Units\n"
        "Valid Update,SKU-UPD,All / Electronics,50.0,20.0,Units\n"
        "Warning Item,SKU-WARN,All / Electronics,10.0,25.0,Units\n"
        ",SKU-NO-NAME,All / Electronics,10.0,5.0,Units\n"
        "No SKU Item,,All / Electronics,10.0,5.0,Units\n"
        "No Price Item,SKU-NO-PRICE,All / Electronics,,5.0,Units\n"
        "Zero Price Item,SKU-ZERO,All / Electronics,0,5.0,Units\n"
        "Neg Price Item,SKU-NEG,All / Electronics,-5.0,2.0,Units\n"
        "Dup SKU Item,SKU-NEW,All / Electronics,35.0,15.0,Units\n"
        "Shared Co Item,SKU-SHARED,All / Electronics,20.0,10.0,Units\n"
        "Other Co Item,SKU-OTHER,All / Electronics,20.0,10.0,Units\n"
        "Odoo Fail Item,SKU-ODOO-FAIL,All / Electronics,40.0,10.0,Units\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooPartialState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        up = client.post(
            "/imports/upload",
            data={"company_id": "1"},
            files={"file": ("mixed.csv", csv_text.encode("utf-8"), "text/csv")},
        )
        assert up.status_code == 201
        job = up.json()
        job_id = job["id"]

        assert client.put(
            f"/imports/{job_id}/mapping",
            json={"mapping": job["mapping"]["suggested_mapping"]},
        ).status_code == 200

        # Validation fails at row level, but dry-run is still allowed
        val_resp = client.post(f"/imports/{job_id}/validate")
        assert val_resp.status_code == 200
        assert val_resp.json()["status"] == "validation_failed"

        dry_resp = client.post(f"/imports/{job_id}/dry-run")
        assert dry_resp.status_code == 200
        dry = dry_resp.json()
        assert dry["total_rows"] == 12
        assert dry["create_count"] == 2  # SKU-NEW, SKU-ODOO-FAIL
        assert dry["update_count"] == 1  # SKU-UPD
        assert dry["warning_count"] == 1  # SKU-WARN
        assert dry["skip_count"] == 8    # 6 invalid + SKU-SHARED + SKU-OTHER
        assert dry["error_count"] == 6

        by_row = {item["row_number"]: item for item in dry["items"]}
        assert by_row[4]["action"] == "WARNING"
        assert "negative profit margin" in by_row[4]["warnings"][0]
        assert by_row[5]["action"] == "SKIP"  # missing name

        # Execute partial import
        run_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert run_resp.status_code == 200
        report = run_resp.json()
        assert report["status"] == "partially_completed"
        assert report["total_rows"] == 12
        assert report["created_count"] == 2  # SKU-NEW + SKU-WARN
        assert report["updated_count"] == 1  # SKU-UPD
        assert report["skipped_count"] == 8
        assert report["failed_count"] == 1   # SKU-ODOO-FAIL
        assert report["warning_count"] == 1
        assert len(report["skipped_rows"]) == 8
        assert len(report["failures"]) == 1
        assert len(report["warnings"]) == 1
        assert report["warnings"][0]["sku"] == "SKU-WARN"
        assert report["failures"][0]["sku"] == "SKU-ODOO-FAIL"

        # Invalid/blocked rows were NEVER sent to Odoo create/write
        created_skus = {
            c[2]["vals_list"][0]["default_code"]
            for c in state.calls
            if c[0] == "product.template" and c[1] == "create"
        }
        assert created_skus == {"SKU-NEW", "SKU-WARN", "SKU-ODOO-FAIL"}
        written_ids = [
            c[2]["ids"][0]
            for c in state.calls
            if c[0] == "product.template" and c[1] == "write"
        ]
        assert written_ids == [101]

        # Downloadable error CSV includes both skipped and failed rows
        csv_resp = client.get(f"/imports/{job_id}/errors.csv")
        assert csv_resp.status_code == 200
        csv_rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert csv_rows[0] == ["row_number", "sku", "product_name", "field", "status", "error_message"]
        assert len(csv_rows) == 10  # 1 header + 8 skipped + 1 failed


def test_job_level_unresolved_uom_or_category_blocks_dry_run_and_run(tmp_path: Path) -> None:
    csv_text = (
        "Product Name,Internal Reference,Product Category,Sales Price,Unit of Measure\n"
        "Item 1,SKU-1,CustomCat,10.0,PKT\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooPartialState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        up = client.post(
            "/imports/upload",
            data={"company_id": "1"},
            files={"file": ("unconfirmed.csv", csv_text.encode("utf-8"), "text/csv")},
        )
        job = up.json()
        job_id = job["id"]
        client.put(
            f"/imports/{job_id}/mapping",
            json={"mapping": job["mapping"]["suggested_mapping"]},
        )

        # Save unconfirmed UOM mapping (confirm=False)
        client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": False,
                "mappings": [{"excel_value": "PKT", "action": "use_existing", "target_uom_id": 1}],
            },
        )
        client.post(f"/imports/{job_id}/validate")
        dry_resp = client.post(f"/imports/{job_id}/dry-run")
        assert dry_resp.status_code == 400
        assert "UOM mappings are not confirmed" in dry_resp.json()["detail"]
