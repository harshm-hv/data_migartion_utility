"""Tests for Step 5: actual import execution, batching, error CSV, and history."""

import csv
import io
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.database import get_db_connection
from backend.app.main import create_app
from backend.app.odoo.client import OdooClient
from backend.app.routes.health import get_odoo_client


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "APP_ENV": "test",
        "UPLOAD_DIR": tmp_path / "uploads",
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test_step5.db').as_posix()}",
        "ODOO_URL": "http://localhost:8069",
        "ODOO_DB": "odoo19_test",
        "ODOO_API_KEY": "test-key",
        "IMPORT_BATCH_SIZE": 20,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class MockOdooExecutionState:
    """Mock Odoo 19 JSON-2 responder supporting read, create, write, and failure injection."""

    def __init__(self, products: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.companies = [{"id": 1, "name": "Company One", "currency_id": [1, "USD"]}]
        self.categories = [
            {"id": 10, "name": "Electronics", "complete_name": "All / Electronics", "parent_id": [1, "All"]},
        ]
        self.uoms = [
            {"id": 1, "name": "Units", "relative_uom_id": False, "relative_factor": 1.0},
        ]
        self.products: list[dict[str, Any]] = list(products or [])
        self.next_id = 500
        self.fail_create_skus: set[str] = set()
        self.timeout_create_skus: set[str] = set()
        self.timeout_all = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.timeout_all:
            raise httpx.ReadTimeout("Odoo timed out", request=request)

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
            if sku in self.timeout_create_skus:
                raise httpx.ReadTimeout("Network timeout during create", request=request)
            if sku in self.fail_create_skus:
                return httpx.Response(400, json={"message": f"Simulated Odoo validation error for {sku}"})
            self.next_id += 1
            new_rec = {
                "id": self.next_id,
                "name": vals.get("name"),
                "default_code": sku,
                "company_id": [vals.get("company_id", 1), "Company One"],
                "product_variant_count": 1,
            }
            self.products.append(new_rec)
            return httpx.Response(200, json=[self.next_id])

        if model == "product.template" and method == "write":
            prod_id = body["ids"][0]
            vals = body["vals"]
            for p in self.products:
                if p["id"] == prod_id:
                    p.update(vals)
            return httpx.Response(200, json=True)

        return httpx.Response(404, json={"message": f"Unhandled {model}.{method}"})


def _prepare_job_for_run(client: TestClient, csv_text: str) -> str:
    up = client.post(
        "/imports/upload",
        data={"company_id": "1", "data_type": "products"},
        files={"file": ("products.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert up.status_code == 201
    job = up.json()
    job_id = job["id"]
    assert client.put(
        f"/imports/{job_id}/mapping",
        json={"mapping": job["mapping"]["suggested_mapping"]},
    ).status_code == 200
    val = client.post(f"/imports/{job_id}/validate")
    assert val.status_code == 200
    assert val.json()["status"] == "validated"
    dry = client.post(f"/imports/{job_id}/dry-run")
    assert dry.status_code == 200
    assert dry.json()["status"] == "dry_run_completed"
    return job_id


def test_run_create_update_blank_preservation_and_company_safety(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,Purchase Cost,UOM,Stock Type\n"
        "New Gadget,SKU-NEW,All / Electronics,30.0,15.0,PCS,Stockable\n"
        "Updated Mouse,SKU-OWN,All / Electronics,45.0,,PCS,Stockable\n"
        "Shared Item,SKU-SHARED,All / Electronics,20.0,10.0,PCS,Consumable\n"
        "Other Co Item,SKU-OTHER,All / Electronics,25.0,12.0,PCS,Stockable\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooExecutionState(
        products=[
            {
                "id": 101,
                "name": "Old Mouse",
                "default_code": "SKU-OWN",
                "standard_price": 18.0,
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
    )
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        job_id = _prepare_job_for_run(client, csv_text)

        # Must require explicit confirm=true
        no_confirm = client.post(f"/imports/{job_id}/run", json={"confirm": False})
        assert no_confirm.status_code == 400

        state.calls.clear()
        run_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert run_resp.status_code == 200
        report = run_resp.json()
        assert report["status"] == "partially_completed"
        assert report["total_rows"] == 4
        assert report["created_count"] == 1
        assert report["updated_count"] == 1
        assert report["skipped_count"] == 2
        assert report["failed_count"] == 0
        assert report["started_at"] <= report["completed_at"]

        # Verify CREATE payload
        create_calls = [c for c in state.calls if c[1] == "create"]
        assert len(create_calls) == 1
        created_vals = create_calls[0][2]["vals_list"][0]
        assert created_vals["company_id"] == 1
        assert created_vals["categ_id"] == 10
        assert created_vals["uom_id"] == 1
        assert created_vals["type"] == "consu"
        assert created_vals["is_storable"] is True

        # Verify UPDATE payload preserved blank Purchase Cost
        write_calls = [c for c in state.calls if c[1] == "write"]
        assert len(write_calls) == 1
        assert write_calls[0][2]["ids"] == [101]
        assert "standard_price" not in write_calls[0][2]["vals"]
        assert state.products[0]["standard_price"] == 18.0

        # Duplicate submission / idempotency check
        dup_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert dup_resp.status_code == 409

        # DB persistence check
        detail = client.get(f"/imports/{job_id}").json()
        assert detail["status"] == "partially_completed"
        assert detail["created_count"] == 1
        assert detail["updated_count"] == 1
        assert detail["skipped_count"] == 2


def test_batch_processing_partial_failure_network_timeout_and_errors_csv(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "=CMD('calc'),SKU-OK-1,All / Electronics,10.0,PCS\n"
        "+BadFormula,SKU-FAIL,All / Electronics,20.0,PCS\n"
        "-TimeoutItem,SKU-TIMEOUT,All / Electronics,30.0,PCS\n"
        "Good Item 2,SKU-OK-2,All / Electronics,40.0,PCS\n"
        "Good Item 3,SKU-OK-3,All / Electronics,50.0,PCS\n"
    )
    settings = _make_settings(tmp_path, IMPORT_BATCH_SIZE=2)
    state = MockOdooExecutionState()
    state.fail_create_skus.add("SKU-FAIL")
    state.timeout_create_skus.add("SKU-TIMEOUT")

    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        job_id = _prepare_job_for_run(client, csv_text)
        state.calls.clear()

        run_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert run_resp.status_code == 200
        report = run_resp.json()
        assert report["status"] == "partially_completed"
        assert report["created_count"] == 3
        assert report["failed_count"] == 2
        assert len(report["failures"]) == 2

        # Batch size 2 across 5 rows -> 3 search_read rechecks on product.template
        product_searches = [
            c for c in state.calls if c[0] == "product.template" and c[1] == "search_read"
        ]
        assert len(product_searches) == 3

        # Timeout CREATE was attempted ONLY ONCE (never blindly retried)
        timeout_creates = [
            c
            for c in state.calls
            if c[1] == "create" and c[2]["vals_list"][0]["default_code"] == "SKU-TIMEOUT"
        ]
        assert len(timeout_creates) == 1

        # Error CSV export & formula injection protection
        csv_resp = client.get(f"/imports/{job_id}/errors.csv")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert rows[0] == ["row_number", "sku", "product_name", "field", "status", "error_message"]
        assert len(rows) == 3
        assert rows[1][1] == "SKU-FAIL"
        assert rows[1][2] == "'+BadFormula"
        assert rows[1][4] == "failed"
        assert rows[2][1] == "SKU-TIMEOUT"
        assert rows[2][2] == "'-TimeoutItem"
        assert rows[2][4] == "failed"


def test_top_level_network_failure_marks_job_failed(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Item 1,SKU-1,All / Electronics,10.0,PCS\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooExecutionState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        job_id = _prepare_job_for_run(client, csv_text)
        state.timeout_all = True

        run_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert run_resp.status_code == 503

        with get_db_connection(settings.DATABASE_URL) as conn:
            row = conn.execute(
                "SELECT status, error_message FROM import_jobs WHERE id = ?;",
                (job_id,),
            ).fetchone()
            assert row["status"] == "failed"
            assert row["error_message"] is not None


def test_import_history_pagination_and_newest_first(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Item 1,SKU-1,All / Electronics,10.0,PCS\n"
    )
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        ids = []
        for idx in range(3):
            resp = client.post(
                "/imports/upload",
                data={"company_id": "1"},
                files={"file": (f"batch_{idx}.csv", csv_text.encode("utf-8"), "text/csv")},
            )
            assert resp.status_code == 201
            ids.append(resp.json()["id"])

        page1 = client.get("/imports?limit=2&offset=0").json()
        assert page1["total"] == 3
        assert len(page1["items"]) == 2
        # Newest-first ordering
        assert page1["items"][0]["id"] == ids[2]
        assert page1["items"][1]["id"] == ids[1]

        page2 = client.get("/imports?limit=2&offset=2").json()
        assert len(page2["items"]) == 1
        assert page2["items"][0]["id"] == ids[0]
