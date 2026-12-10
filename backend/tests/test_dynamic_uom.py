"""Tests for Dynamic UOM Mapping & Conversion using Odoo 19 `uom.uom` fields."""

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
        DATABASE_URL=f"sqlite:///{(tmp_path / 'test_uom.db').as_posix()}",
        ODOO_URL="http://localhost:8069",
        ODOO_DB="odoo19_test",
        ODOO_API_KEY="test-key",
    )


class MockOdooUomState:
    """In-memory mock Odoo 19 server supporting `uom.uom` read/create and product creation."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.companies = [{"id": 1, "name": "Company One", "currency_id": [1, "USD"]}]
        self.categories = [
            {"id": 10, "name": "Electronics", "complete_name": "All / Electronics", "parent_id": [1, "All"]},
        ]
        self.uoms: list[dict[str, Any]] = [
            {"id": 1, "name": "Units", "relative_uom_id": False, "relative_factor": 1.0},
            {"id": 2, "name": "Hours", "relative_uom_id": False, "relative_factor": 1.0},
            {"id": 3, "name": "Dozen", "relative_uom_id": [1, "Units"], "relative_factor": 12.0},
        ]
        self.products: list[dict[str, Any]] = []
        self.next_uom_id = 10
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
        if model == "uom.uom" and method == "create":
            vals = body["vals_list"][0]
            self.next_uom_id += 1
            rel_id = vals.get("relative_uom_id")
            rel_val: Any = False
            if rel_id is not None:
                rel_name = next(u["name"] for u in self.uoms if u["id"] == rel_id)
                rel_val = [rel_id, rel_name]
            self.uoms.append(
                {
                    "id": self.next_uom_id,
                    "name": vals["name"],
                    "relative_uom_id": rel_val,
                    "relative_factor": vals.get("relative_factor", 1.0),
                }
            )
            return httpx.Response(200, json=[self.next_uom_id])
        if model == "product.template" and method == "search_read":
            domain = body.get("domain", [])
            skus = set(domain[0][2]) if domain else set()
            matched = [p for p in self.products if p.get("default_code") in skus]
            return httpx.Response(200, json=matched)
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
        files={"file": ("uoms.csv", csv_text.encode("utf-8"), "text/csv")},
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


def test_odoo_uoms_and_dynamic_suggestions_never_guess_pack_or_box(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Mouse,SKU-1,All / Electronics,25.0,PCS\n"
        "Pen Pack,SKU-2,All / Electronics,12.0,PKT\n"
        "Cable Box,SKU-3,All / Electronics,60.0,BOX\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooUomState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        # GET /odoo/uoms
        uoms_resp = client.get("/odoo/uoms")
        assert uoms_resp.status_code == 200
        assert uoms_resp.json()["count"] == 3
        dozen = next(u for u in uoms_resp.json()["uoms"] if u["name"] == "Dozen")
        assert dozen["relative_uom_id"] == 1
        assert dozen["relative_uom_name"] == "Units"
        assert dozen["relative_factor"] == 12.0

        job_id = _upload_and_confirm_columns(client, csv_text)
        preview_resp = client.get(f"/imports/{job_id}/uom-mappings")
        assert preview_resp.status_code == 200
        preview = preview_resp.json()
        assert preview["confirmed"] is False
        assert preview["uom_column"] == "UOM"

        by_val = {m["excel_value"]: m for m in preview["mappings"]}
        assert by_val["PCS"]["action"] == "use_existing"
        assert by_val["PCS"]["target_uom_id"] == 1
        assert by_val["PCS"]["status"] == "suggested"

        # Never assumes universal ratios for PKT / BOX
        assert by_val["PKT"]["status"] == "needs_configuration"
        assert by_val["PKT"]["relative_factor"] is None
        assert by_val["PKT"]["conversion_preview"] is None
        assert by_val["BOX"]["status"] == "needs_configuration"
        assert by_val["BOX"]["relative_factor"] is None


def test_uom_validation_prevents_duplicates_and_incompatible_conversions(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Pen Pack,SKU-1,All / Electronics,12.0,PKT\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooUomState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        job_id = _upload_and_confirm_columns(client, csv_text)

        # Missing relative_uom_id when relative_factor != 1.0 (Odoo 19 _check_factor)
        bad_ref = client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": True,
                "mappings": [
                    {
                        "excel_value": "PKT",
                        "action": "create_new",
                        "new_uom_name": "Pack",
                        "relative_uom_id": None,
                        "relative_factor": 6.0,
                    }
                ],
            },
        )
        assert bad_ref.status_code == 400
        assert "Reference UOM" in bad_ref.json()["detail"]

        # Incompatible conversion against existing Odoo UOM ("Dozen" is already 12 Units)
        incompat = client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": True,
                "mappings": [
                    {
                        "excel_value": "PKT",
                        "action": "create_new",
                        "new_uom_name": "Dozen",
                        "relative_uom_id": 1,
                        "relative_factor": 6.0,
                    }
                ],
            },
        )
        assert incompat.status_code == 400
        assert "Incompatible conversion" in incompat.json()["detail"]

        # Duplicate prevention: matching existing "Dozen" (12 Units) reuses ID 3 without creating
        reuse = client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": True,
                "create_in_odoo": True,
                "mappings": [
                    {
                        "excel_value": "PKT",
                        "action": "create_new",
                        "new_uom_name": "Dozen",
                        "relative_uom_id": 1,
                        "relative_factor": 12.0,
                    }
                ],
            },
        )
        assert reuse.status_code == 200
        assert reuse.json()["created_uom_count"] == 0
        assert reuse.json()["mappings"][0]["target_uom_id"] == 3
        assert reuse.json()["mappings"][0]["conversion_preview"] == "1 Dozen = 12 Units"


def test_dynamic_uom_confirm_preview_dry_run_and_import_execution(tmp_path: Path) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Mouse,SKU-1,All / Electronics,25.0,PCS\n"
        "Pen Pack,SKU-2,All / Electronics,12.0,PKT\n"
        "Cable Box,SKU-3,All / Electronics,60.0,BOX\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooUomState()
    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(state.handler)
    )

    with TestClient(app) as client:
        job_id = _upload_and_confirm_columns(client, csv_text)

        # Confirm custom conversions (without creating in Odoo yet; create_in_odoo=False)
        confirm_resp = client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": True,
                "create_in_odoo": False,
                "mappings": [
                    {"excel_value": "PCS", "action": "use_existing", "target_uom_id": 1},
                    {
                        "excel_value": "PKT",
                        "action": "create_new",
                        "new_uom_name": "Pack",
                        "relative_uom_id": 1,
                        "relative_factor": 6,
                    },
                    {
                        "excel_value": "BOX",
                        "action": "create_new",
                        "new_uom_name": "Box",
                        "relative_uom_id": 1,
                        "relative_factor": 24,
                    },
                ],
            },
        )
        assert confirm_resp.status_code == 200
        c_body = confirm_resp.json()
        assert c_body["confirmed"] is True
        assert c_body["created_uom_count"] == 0
        previews = {m["excel_value"]: m["conversion_preview"] for m in c_body["mappings"]}
        assert previews["PKT"] == "1 Pack = 6 Units"
        assert previews["BOX"] == "1 Box = 24 Units"

        # Zero uom.uom create calls before actual execution
        assert not any(c[0] == "uom.uom" and c[1] == "create" for c in state.calls)

        # Validate & Dry Run succeed with confirmed pending UOMs
        val_resp = client.post(f"/imports/{job_id}/validate")
        assert val_resp.status_code == 200
        assert val_resp.json()["status"] == "validated"

        dry_resp = client.post(f"/imports/{job_id}/dry-run")
        assert dry_resp.status_code == 200
        assert dry_resp.json()["create_count"] == 3

        # Actual import creates Pack & Box in Odoo 19 using relative_uom_id & relative_factor
        run_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert run_resp.status_code == 200
        assert run_resp.json()["status"] == "completed"
        assert run_resp.json()["created_count"] == 3

        uom_creates = [c[2]["vals_list"][0] for c in state.calls if c[0] == "uom.uom" and c[1] == "create"]
        assert len(uom_creates) == 2
        assert uom_creates[0] == {"name": "Pack", "relative_factor": 6.0, "relative_uom_id": 1}
        assert uom_creates[1] == {"name": "Box", "relative_factor": 24.0, "relative_uom_id": 1}

        # Products were created with real integer uom_id values
        prod_uoms = {p["default_code"]: p["uom_id"] for p in state.products}
        assert prod_uoms["SKU-1"] == 1
        assert isinstance(prod_uoms["SKU-2"], int) and prod_uoms["SKU-2"] > 10
        assert isinstance(prod_uoms["SKU-3"], int) and prod_uoms["SKU-3"] > 10

        # Saved mapping on job now has the generated Odoo UOM IDs
        saved_uoms = client.get(f"/imports/{job_id}/uom-mappings").json()["mappings"]
        pkt_entry = next(m for m in saved_uoms if m["excel_value"] == "PKT")
        assert pkt_entry["target_uom_id"] == prod_uoms["SKU-2"]


def test_uom_category_compatibility_invalid_factor_and_creation_failure_blocks_only_dependent_rows(
    tmp_path: Path,
) -> None:
    csv_text = (
        "Item Name,SKU,Product Group,Selling Price,UOM\n"
        "Mouse,SKU-1,All / Electronics,25.0,PCS\n"
        "Pen Pack,SKU-2,All / Electronics,12.0,PKT\n"
    )
    settings = _make_settings(tmp_path)
    state = MockOdooUomState()

    def failing_handler(request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        if parts[2] == "uom.uom" and parts[3] == "create":
            return httpx.Response(400, json={"message": "Simulated Odoo UOM create error"})
        return state.handler(request)

    app = create_app(settings)
    app.dependency_overrides[get_odoo_client] = lambda: OdooClient.from_settings(
        settings, transport=httpx.MockTransport(failing_handler)
    )

    with TestClient(app) as client:
        job_id = _upload_and_confirm_columns(client, csv_text)

        # Incompatible UOM category (Units ref vs Hours category)
        bad_cat = client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": True,
                "mappings": [
                    {"excel_value": "PCS", "action": "use_existing", "target_uom_id": 1},
                    {
                        "excel_value": "PKT",
                        "action": "create_new",
                        "new_uom_name": "Pack",
                        "uom_category": "Hours",
                        "relative_uom_id": 1,
                        "relative_factor": 6.0,
                    },
                ],
            },
        )
        assert bad_cat.status_code == 400
        assert "Incompatible UOM category" in bad_cat.json()["detail"]

        # Negative/zero factor rejected
        bad_factor = client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": True,
                "mappings": [
                    {"excel_value": "PCS", "action": "use_existing", "target_uom_id": 1},
                    {
                        "excel_value": "PKT",
                        "action": "create_new",
                        "new_uom_name": "Pack",
                        "uom_category": "Units",
                        "relative_uom_id": 1,
                        "relative_factor": 0,
                    },
                ],
            },
        )
        assert bad_factor.status_code == 400

        # Valid category & factor confirmed (create_in_odoo=False)
        ok_conf = client.put(
            f"/imports/{job_id}/uom-mappings",
            json={
                "confirm": True,
                "create_in_odoo": False,
                "mappings": [
                    {"excel_value": "PCS", "action": "use_existing", "target_uom_id": 1},
                    {
                        "excel_value": "PKT",
                        "action": "create_new",
                        "new_uom_name": "Pack",
                        "uom_category": "Units",
                        "relative_uom_id": 1,
                        "relative_factor": 6.0,
                    },
                ],
            },
        )
        assert ok_conf.status_code == 200
        assert ok_conf.json()["mappings"][1]["uom_category"] == "Units"

        assert client.post(f"/imports/{job_id}/validate").json()["status"] == "validated"
        assert client.post(f"/imports/{job_id}/dry-run").json()["create_count"] == 2

        # During /run, uom.uom create fails for Pack -> SKU-2 is blocked/skipped, SKU-1 succeeds
        run_resp = client.post(f"/imports/{job_id}/run", json={"confirm": True})
        assert run_resp.status_code == 200
        report = run_resp.json()
        assert report["status"] == "partially_completed"
        assert report["created_count"] == 1
        assert report["skipped_count"] == 1
        assert report["skipped_rows"][0]["sku"] == "SKU-2"
        assert "Failed to create UOM 'Pack'" in report["skipped_rows"][0]["message"]
