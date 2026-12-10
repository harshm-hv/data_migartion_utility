"""Tests for Dynamic Odoo Product Category Mapping (root, nested, unmatched, ambiguous)."""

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
        DATABASE_URL=f"sqlite:///{(tmp_path / 'test_category.db').as_posix()}",
        ODOO_URL="http://localhost:8069",
        ODOO_DB="odoo19_test",
        ODOO_API_KEY="test-key",
    )


class MockOdooCategoryState:
    """In-memory mock Odoo 19 server with root, nested, and ambiguous categories."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.companies = [{"id": 1, "name": "Company One", "currency_id": [1, "USD"]}]
        self.categories: list[dict[str, Any]] = [
            {"id": 1, "name": "Goods", "complete_name": "Goods", "parent_id": False},
            {"id": 2, "name": "Electronics", "complete_name": "Goods / Electronics", "parent_id": [1, "Goods"]},
            {"id": 3, "name": "Cables", "complete_name": "Goods / Electronics / Cables", "parent_id": [2, "Electronics"]},
            {"id": 4, "name": "Monitors", "complete_name": "Goods / Electronics / Monitors", "parent_id": [2, "Electronics"]},
            {"id": 5, "name": "Office", "complete_name": "Goods / Office", "parent_id": [1, "Goods"]},
            {"id": 6, "name": "Monitors", "complete_name": "Goods / Office / Monitors", "parent_id": [5, "Office"]},
        ]
        self.uoms = [
            {"id": 1, "name": "Units", "relative_uom_id": False, "relative_factor": 1.0},
        ]
        self.products: list[dict[str, Any]] = []
        self.next_prod_id = 500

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
            return httpx.Response(200, json=[])
        if model == "product.template" and method == "create":
            vals = body["vals_list"][0]
            self.next_prod_id += 1
            self.products.append({"id": self.next_prod_id, **vals})
            return httpx.Response(200, json=[self.next_prod_id])
        return httpx.Response(404, json={"message": f"Unhandled {model}.{method}"})


def _upload_and_confirm_columns(client: TestClient, csv_text: str) -> str:
    up = client.post(
        "/imports/upload",
        data={"company_id": "1"},
        files={"file": ("cats.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert up.status_code == 201
    job = up.json()
    job_id = job["id"]
    conf = client.put(
        f"/imports/{job_id}/mapping",
        json={"mapping": job["mapping"]["suggested_mapping"]},
    )
    assert conf.status_code == 200
    return job_id


def test_dynamic_category_matching_root_nested_ambiguous_and_unmatched(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Root Item,SKU-1,Goods,10.0,Units\n"
        "Nested Path Item,SKU-2,Goods/Electronics,20.0,Units\n"
        "Leaf Name Item,SKU-3,Cables,15.0,Units\n"
        "Ambiguous Item,SKU-4,Monitors,150.0,Units\n"
        "Unmatched Item,SKU-5,Custom Dept,30.0,Units\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooCategoryState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        # GET /odoo/categories
        cats_resp = client.get("/odoo/categories")
        assert cats_resp.status_code == 200
        assert cats_resp.json()["count"] == 6

        job_id = _upload_and_confirm_columns(client, csv_text)
        preview_resp = client.get(f"/imports/{job_id}/category-mappings")
        assert preview_resp.status_code == 200
        preview = preview_resp.json()
        assert preview["confirmed"] is False
        assert preview["category_column"] == "Product Group"

        by_val = {m["excel_value"]: m for m in preview["mappings"]}
        assert by_val["Goods"]["status"] == "suggested"
        assert by_val["Goods"]["target_category_id"] == 1

        assert by_val["Goods/Electronics"]["status"] == "suggested"
        assert by_val["Goods/Electronics"]["target_category_id"] == 2

        assert by_val["Cables"]["status"] == "suggested"
        assert by_val["Cables"]["target_category_id"] == 3

        assert by_val["Monitors"]["status"] == "needs_configuration"
        assert by_val["Monitors"]["target_category_id"] is None

        assert by_val["Custom Dept"]["status"] == "needs_configuration"
        assert by_val["Custom Dept"]["target_category_id"] is None

        # Never creates categories automatically
        assert not any(c[0] == "product.category" and c[1] == "create" for c in state.calls)


def test_confirm_category_mappings_reused_in_validate_dry_run_and_import(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Root Item,SKU-1,Goods,10.0,Units\n"
        "Ambiguous Item,SKU-2,Monitors,150.0,Units\n"
        "Custom Dept Item,SKU-3,Custom Dept,30.0,Units\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooCategoryState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        job_id = _upload_and_confirm_columns(client, csv_text)

        # Reject invalid target_category_id
        bad_resp = client.put(
            f"/imports/{job_id}/category-mappings",
            json={
                "confirm": True,
                "mappings": [
                    {"excel_value": "Goods", "action": "use_existing", "target_category_id": 1},
                    {"excel_value": "Monitors", "action": "use_existing", "target_category_id": 999},
                    {"excel_value": "Custom Dept", "action": "use_existing", "target_category_id": 5},
                ],
            },
        )
        assert bad_resp.status_code == 400

        # Confirm valid category mappings
        ok_resp = client.put(
            f"/imports/{job_id}/category-mappings",
            json={
                "confirm": True,
                "mappings": [
                    {"excel_value": "Goods", "action": "use_existing", "target_category_id": 1},
                    {"excel_value": "Monitors", "action": "use_existing", "target_category_id": 4},
                    {"excel_value": "Custom Dept", "action": "use_existing", "target_category_id": 5},
                ],
            },
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["confirmed"] is True

        # Validate -> Dry Run -> Run all reuse confirmed mappings
        assert client.post(f"/imports/{job_id}/validate").json()["status"] == "validated"
        dry = client.post(f"/imports/{job_id}/dry-run").json()
        assert dry["create_count"] == 3

        run = client.post(f"/imports/{job_id}/run", json={"confirm": True}).json()
        assert run["status"] == "completed"
        assert run["created_count"] == 3

        prod_cats = {p["default_code"]: p["categ_id"] for p in state.products}
        assert prod_cats == {"SKU-1": 1, "SKU-2": 4, "SKU-3": 5}
        assert not any(c[0] == "product.category" and c[1] == "create" for c in state.calls)


def test_all_prefix_matches_root_level_nested_and_blocks_ambiguous(tmp_path: Path) -> None:
    csv_text = (
        "Product Name,Internal Reference,Product Category,Sales Price,Unit of Measure\n"
        "Item 1,SKU-1,All / Electronics,10.0,Units\n"
        "Item 2,SKU-2,All / Office Furniture,20.0,Units\n"
        "Item 3,SKU-3,All / Stationery & Supplies,5.0,Units\n"
        "Item 4,SKU-4,All / Networking & IT,30.0,Units\n"
        "Item 5,SKU-5,All / Safety & PPE,15.0,Units\n"
        "Item 6,SKU-6,All / Services,100.0,Units\n"
        "Item 7,SKU-7,All/Goods / Cables,12.0,Units\n"
        "Item 8,SKU-8,All / Monitors,199.0,Units\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooCategoryState()
    state.categories = [
        {"id": 3, "name": "Services", "complete_name": "Services", "parent_id": False},
        {"id": 4, "name": "Electronics", "complete_name": "Electronics", "parent_id": False},
        {"id": 5, "name": "Office Furniture", "complete_name": "Office Furniture", "parent_id": False},
        {"id": 6, "name": "Stationery & Supplies", "complete_name": "Stationery & Supplies", "parent_id": False},
        {"id": 7, "name": "Networking & IT", "complete_name": "Networking & IT", "parent_id": False},
        {"id": 8, "name": "Safety & PPE", "complete_name": "Safety & PPE", "parent_id": False},
        {"id": 9, "name": "Goods", "complete_name": "Goods", "parent_id": False},
        {"id": 10, "name": "Cables", "complete_name": "Goods / Cables", "parent_id": [9, "Goods"]},
        {"id": 11, "name": "Monitors", "complete_name": "Electronics / Monitors", "parent_id": [4, "Electronics"]},
        {"id": 12, "name": "Monitors", "complete_name": "Office Furniture / Monitors", "parent_id": [5, "Office Furniture"]},
    ]
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        job_id = _upload_and_confirm_columns(client, csv_text)
        preview = client.get(f"/imports/{job_id}/category-mappings").json()
        by_val = {m["excel_value"]: m for m in preview["mappings"]}

        assert by_val["All / Electronics"]["target_category_id"] == 4
        assert by_val["All / Office Furniture"]["target_category_id"] == 5
        assert by_val["All / Stationery & Supplies"]["target_category_id"] == 6
        assert by_val["All / Networking & IT"]["target_category_id"] == 7
        assert by_val["All / Safety & PPE"]["target_category_id"] == 8
        assert by_val["All / Services"]["target_category_id"] == 3
        assert by_val["All/Goods / Cables"]["target_category_id"] == 10

        # Ambiguous 'All / Monitors' must NOT auto-match
        assert by_val["All / Monitors"]["status"] == "needs_configuration"
        assert by_val["All / Monitors"]["target_category_id"] is None
        assert "Ambiguous" in by_val["All / Monitors"]["suggestion_reason"]

        # Never creates categories automatically
        assert not any(c[0] == "product.category" and c[1] == "create" for c in state.calls)
