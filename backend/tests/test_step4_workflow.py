"""Tests for Step 4: mapping confirmation, Odoo reference validation, and dry run."""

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
        DATABASE_URL=f"sqlite:///{(tmp_path / 'test_step4.db').as_posix()}",
        ODOO_URL="http://localhost:8069",
        ODOO_DB="odoo19_test",
        ODOO_API_KEY="test-key",
    )


class MockOdooState:
    """In-memory mock Odoo 19 JSON-2 responder tracking all RPC calls."""

    def __init__(self, products: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.categories = [
            {"id": 10, "name": "Electronics", "complete_name": "All / Electronics", "parent_id": [1, "All"]},
            {"id": 11, "name": "Office Furniture", "complete_name": "All / Office Furniture", "parent_id": [1, "All"]},
        ]
        self.uoms = [
            {"id": 1, "name": "Units", "relative_uom_id": False, "relative_factor": 1.0},
            {"id": 2, "name": "Box", "relative_uom_id": [1, "Units"], "relative_factor": 12.0},
        ]
        self.products = products if products is not None else []

    def handler(self, request: httpx.Request) -> httpx.Response:
        # Path is /json/2/<model>/<method>
        parts = request.url.path.strip("/").split("/")
        model, method = parts[2], parts[3]
        self.calls.append((model, method))

        if method != "search_read":
            return httpx.Response(500, json={"message": f"Unexpected write method {method}"})

        if model == "product.category":
            return httpx.Response(200, json=self.categories)
        if model == "uom.uom":
            return httpx.Response(200, json=self.uoms)
        if model == "product.template":
            body = json.loads(request.content.decode("utf-8"))
            domain = body.get("domain", [])
            skus = set(domain[0][2]) if domain else set()
            matched = [p for p in self.products if p.get("default_code") in skus]
            return httpx.Response(200, json=matched)
        return httpx.Response(404, json={"message": f"Unknown model {model}"})


def _upload_csv(client: TestClient, csv_text: str) -> dict[str, Any]:
    resp = client.post(
        "/imports/upload",
        data={"company_id": "1", "data_type": "products"},
        files={"file": ("products.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 201
    return resp.json()


def test_mapping_confirmation_valid_and_invalid_cases(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Sales Price,UnknownCol\n"
        "Mouse,SKU-1,25.0,abc\n"
    )
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        uploaded = _upload_csv(client, csv_text)
        job_id = uploaded["id"]

        # Cannot validate before mapping is confirmed
        val_before = client.post(f"/imports/{job_id}/validate")
        assert val_before.status_code == 400

        # Invalid/unsupported Odoo field
        bad_field = client.put(
            f"/imports/{job_id}/mapping",
            json={
                "mapping": {
                    "Item Name": "name",
                    "SKU": "default_code",
                    "Sales Price": "non_existent_field",
                    "UnknownCol": None,
                }
            },
        )
        assert bad_field.status_code == 400

        # Missing required mapping (default_code omitted)
        missing_req = client.put(
            f"/imports/{job_id}/mapping",
            json={
                "mapping": {
                    "Item Name": "name",
                    "SKU": None,
                    "Sales Price": "list_price",
                    "UnknownCol": None,
                }
            },
        )
        assert missing_req.status_code == 400

        # Valid confirmation (admin keeps UnknownCol unmapped as None)
        ok_resp = client.put(
            f"/imports/{job_id}/mapping",
            json={
                "mapping": {
                    "Item Name": "name",
                    "SKU": "default_code",
                    "Sales Price": "list_price",
                    "UnknownCol": None,
                }
            },
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["status"] == "mapping_confirmed"
        assert body["mapping"]["confirmed"] is True
        assert body["mapping"]["unknown_columns"] == ["UnknownCol"]
        assert body["mapping"]["suggested_mapping"]["UnknownCol"] is None


def test_validate_category_uom_and_duplicate_sku(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Mouse,SKU-1,All / Electronics,25.0,PCS\n"
        "Keyboard,SKU-1,Unknown Category,50.0,InvalidUOM\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        uploaded = _upload_csv(client, csv_text)
        job_id = uploaded["id"]

        confirm = client.put(
            f"/imports/{job_id}/mapping",
            json={"mapping": uploaded["mapping"]["suggested_mapping"]},
        )
        assert confirm.status_code == 200

        val_resp = client.post(f"/imports/{job_id}/validate")
        assert val_resp.status_code == 200
        val_body = val_resp.json()
        assert val_body["status"] == "validation_failed"
        assert val_body["validation"]["is_valid"] is False

        messages = [i["message"] for i in val_body["validation"]["issues"]]
        assert any("Duplicate SKU 'SKU-1'" in m for m in messages)
        assert any("Unknown Category" in m for m in messages)
        assert any("InvalidUOM" in m for m in messages)

        # Dry run is allowed even when validation_failed; invalid row is classified as SKIP
        dry_resp = client.post(f"/imports/{job_id}/dry-run")
        assert dry_resp.status_code == 200
        dry = dry_resp.json()
        assert dry["create_count"] == 1
        assert dry["skip_count"] == 1
        assert dry["error_count"] == 1
        assert dry["items"][1]["action"] == "SKIP"


def test_dry_run_classifications_company_safety_and_read_only(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,Purchase Cost,UOM,Stock Type\n"
        "New Gadget,SKU-NEW,All / Electronics,30.0,15.0,PCS,Stockable\n"
        "Updated Mouse,SKU-OWN,All / Electronics,45.0,,PCS,Stockable\n"
        "Shared Item,SKU-SHARED,All / Electronics,20.0,10.0,PCS,Consumable\n"
        "Other Co Item,SKU-OTHER,All / Electronics,25.0,12.0,PCS,Stockable\n"
        "Multi Variant,SKU-MULTI,All / Electronics,99.0,40.0,PCS,Stockable\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooState(
        products=[
            {
                "id": 101,
                "name": "Old Mouse",
                "default_code": "SKU-OWN",
                "company_id": [1, "Company One"],
                "product_variant_count": 1,
            },
            {
                "id": 102,
                "name": "Global Shared",
                "default_code": "SKU-SHARED",
                "company_id": False,
                "product_variant_count": 1,
            },
            {
                "id": 103,
                "name": "Company Two Item",
                "default_code": "SKU-OTHER",
                "company_id": [2, "Company Two"],
                "product_variant_count": 1,
            },
            {
                "id": 104,
                "name": "T-Shirt Variants",
                "default_code": "SKU-MULTI",
                "company_id": [1, "Company One"],
                "product_variant_count": 3,
            },
        ]
    )
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        uploaded = _upload_csv(client, csv_text)
        job_id = uploaded["id"]

        client.put(
            f"/imports/{job_id}/mapping",
            json={"mapping": uploaded["mapping"]["suggested_mapping"]},
        )

        val_resp = client.post(f"/imports/{job_id}/validate")
        assert val_resp.status_code == 200
        val_body = val_resp.json()
        assert val_body["status"] == "validated"
        assert val_body["validation"]["is_valid"] is True
        assert val_body["validation"]["warning_count"] == 3
        warn_msgs = [i["message"] for i in val_body["validation"]["issues"]]
        assert any("Shared product (company_id=False)" in m for m in warn_msgs)
        assert any("belongs to another company" in m for m in warn_msgs)
        assert any("multiple variants" in m for m in warn_msgs)

        # Reset call log before dry-run to verify dry-run rechecks Odoo read-only
        state.calls.clear()

        dry_resp = client.post(f"/imports/{job_id}/dry-run")
        assert dry_resp.status_code == 200
        dry = dry_resp.json()
        assert dry["status"] == "dry_run_completed"
        assert dry["selected_company_id"] == 1
        assert dry["total_rows"] == 5
        assert dry["create_count"] == 1
        assert dry["update_count"] == 1
        assert dry["skip_count"] == 3
        assert dry["error_count"] == 0

        by_sku = {item["sku"]: item for item in dry["items"]}
        assert by_sku["SKU-NEW"]["action"] == "CREATE"
        assert by_sku["SKU-NEW"]["fields_to_apply"]["company_id"] == 1
        assert by_sku["SKU-NEW"]["fields_to_apply"]["type"] == "consu"
        assert by_sku["SKU-NEW"]["fields_to_apply"]["is_storable"] is True

        assert by_sku["SKU-OWN"]["action"] == "UPDATE"
        assert by_sku["SKU-OWN"]["matched_odoo_id"] == 101
        # Blank Purchase Cost cell must NOT be in fields_to_apply (preserves existing Odoo value)
        assert "standard_price" not in by_sku["SKU-OWN"]["fields_to_apply"]
        assert by_sku["SKU-OWN"]["fields_to_apply"]["list_price"] == 45.0

        assert by_sku["SKU-SHARED"]["action"] == "SKIP"
        assert by_sku["SKU-OTHER"]["action"] == "SKIP"
        assert by_sku["SKU-MULTI"]["action"] == "SKIP"

        # Confirm dry-run rechecked Odoo and performed ZERO write calls
        assert len(state.calls) == 3
        assert all(method == "search_read" for _, method in state.calls)


def test_dry_run_rechecks_odoo_and_reports_error_on_stale_reference(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Mouse,SKU-1,All / Electronics,25.0,PCS\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        uploaded = _upload_csv(client, csv_text)
        job_id = uploaded["id"]
        client.put(
            f"/imports/{job_id}/mapping",
            json={"mapping": uploaded["mapping"]["suggested_mapping"]},
        )
        assert client.post(f"/imports/{job_id}/validate").json()["status"] == "validated"

        # Simulate category being deleted in Odoo before dry-run
        state.categories = []
        dry_resp = client.post(f"/imports/{job_id}/dry-run")
        assert dry_resp.status_code == 200
        dry = dry_resp.json()
        assert dry["error_count"] == 1
        assert dry["skip_count"] == 1
        assert dry["items"][0]["action"] == "SKIP"
        assert "not found in Odoo" in dry["items"][0]["reason"]
