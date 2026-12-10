"""Tests for Excel/CSV parsing, column mapping, validation, and /imports endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.importer.mapper import suggest_column_mappings
from backend.app.importer.parser import ParsedRow
from backend.app.importer.validator import validate_rows
from backend.app.main import create_app

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "APP_ENV": "test",
        "UPLOAD_DIR": tmp_path / "uploads",
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test_import.db').as_posix()}",
        "ODOO_URL": "",
        "ODOO_DB": "",
        "ODOO_API_KEY": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_upload_standard_excel_and_get_job(tmp_path: Path) -> None:
    sample_file = SAMPLE_DIR / "Odoo_Standard_Products.xlsx"
    assert sample_file.exists()

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        with sample_file.open("rb") as fh:
            resp = client.post(
                "/imports/upload",
                data={"company_id": "1", "data_type": "products"},
                files={
                    "file": (
                        "Odoo_Standard_Products.xlsx",
                        fh,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
        assert resp.status_code == 201
        body = resp.json()
        assert body["company_id"] == 1
        assert body["data_type"] == "products"
        assert body["file_type"] == "xlsx"
        assert body["sheet_names"] == ["Products"]
        assert body["selected_sheet"] == "Products"
        assert body["row_count"] == 25
        assert len(body["sample_rows"]) == 5

        mapping = body["mapping"]
        assert mapping["requires_confirmation"] is True
        assert mapping["confirmed"] is False
        assert mapping["unknown_columns"] == []
        assert mapping["missing_required_fields"] == []
        assert mapping["suggested_mapping"]["Product Name"] == "name"
        assert mapping["suggested_mapping"]["Internal Reference"] == "default_code"
        assert mapping["suggested_mapping"]["Sales Price"] == "list_price"

        validation = body["validation"]
        assert validation["total_rows"] == 25
        assert validation["error_count"] > 0
        assert validation["warning_count"] >= 1
        messages = [issue["message"] for issue in validation["issues"]]
        assert any("Duplicate SKU 'SKU-ELC-001'" in m for m in messages)

        # Original uploaded file is preserved on disk
        saved_files = list((tmp_path / "uploads").glob(f"{body['id']}_*"))
        assert len(saved_files) == 1

        # GET /imports/{id} returns the same persisted metadata
        detail_resp = client.get(f"/imports/{body['id']}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["id"] == body["id"]
        assert detail["row_count"] == 25
        assert detail["validation"]["error_count"] == validation["error_count"]


def test_upload_company_raw_excel(tmp_path: Path) -> None:
    sample_file = SAMPLE_DIR / "Company_Raw_Products.xlsx"
    assert sample_file.exists()

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        with sample_file.open("rb") as fh:
            resp = client.post(
                "/imports/upload",
                data={"company_id": "2", "data_type": "products"},
                files={
                    "file": (
                        "Company_Raw_Products.xlsx",
                        fh,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
        assert resp.status_code == 201
        body = resp.json()
        assert body["sheet_names"] == ["Product_Master"]
        assert body["row_count"] == 25

        suggested = body["mapping"]["suggested_mapping"]
        assert suggested["Product Code"] == "default_code"
        assert suggested["Item Name"] == "name"
        assert suggested["Product Group"] == "categ_id"
        assert suggested["Selling Price"] == "list_price"
        assert suggested["Purchase Cost"] == "standard_price"
        assert suggested["EAN / UPC"] == "barcode"
        assert suggested["Stock Type"] == "type"
        assert suggested["UOM"] == "uom_id"
        assert suggested["Net Weight"] == "weight"
        assert suggested["Remarks"] == "description"
        assert body["mapping"]["unknown_columns"] == []

        messages = [issue["message"] for issue in body["validation"]["issues"]]
        assert any("Duplicate SKU 'PRD-1001'" in m for m in messages)
        assert any("Duplicate SKU 'PRD-1004'" in m for m in messages)


def test_csv_upload_and_unknown_columns_not_guessed(tmp_path: Path) -> None:
    csv_content = (
        "Item Name,SKU,Sales Price,Product Category,Custom Mystery Col\n"
        "Desk Lamp,SKU-101,19.99,All / Lighting,foo\n"
        "Office Chair,SKU-102,129.00,All / Furniture,bar\n"
    ).encode("utf-8")

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        resp = client.post(
            "/imports/upload",
            data={"company_id": "1"},
            files={"file": ("products.csv", csv_content, "text/csv")},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["file_type"] == "csv"
        assert body["sheet_names"] == []
        assert body["row_count"] == 2
        assert body["mapping"]["unknown_columns"] == ["Custom Mystery Col"]
        assert body["mapping"]["suggested_mapping"]["Custom Mystery Col"] is None
        assert body["validation"]["is_valid"] is True
        assert body["validation"]["error_count"] == 0


def test_invalid_upload_cases_and_not_found(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path, MAX_UPLOAD_SIZE=100))
    with TestClient(app) as client:
        # Unsupported extension
        r1 = client.post(
            "/imports/upload",
            data={"company_id": "1"},
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert r1.status_code == 400

        # Empty file
        r2 = client.post(
            "/imports/upload",
            data={"company_id": "1"},
            files={"file": ("empty.csv", b"", "text/csv")},
        )
        assert r2.status_code == 400

        # Corrupted xlsx
        r3 = client.post(
            "/imports/upload",
            data={"company_id": "1"},
            files={"file": ("bad.xlsx", b"not-a-zip", "application/octet-stream")},
        )
        assert r3.status_code == 400

        # Unsupported data_type
        r4 = client.post(
            "/imports/upload",
            data={"company_id": "1", "data_type": "stock_quant"},
            files={"file": ("ok.csv", b"a,b\n1,2\n", "text/csv")},
        )
        assert r4.status_code == 400

        # Exceeds MAX_UPLOAD_SIZE
        r5 = client.post(
            "/imports/upload",
            data={"company_id": "1"},
            files={"file": ("big.csv", b"a,b\n" + b"x,y\n" * 50, "text/csv")},
        )
        assert r5.status_code == 413

        # Missing job ID
        r6 = client.get("/imports/non-existent-id")
        assert r6.status_code == 404


def test_mapping_never_guesses_unknown_columns() -> None:
    result = suggest_column_mappings(["Product Name", "Internal Reference", "ZebraFactor"])
    assert result.suggested_mapping["Product Name"] == "name"
    assert result.suggested_mapping["Internal Reference"] == "default_code"
    assert result.suggested_mapping["ZebraFactor"] is None
    assert result.unknown_columns == ["ZebraFactor"]
    assert result.requires_confirmation is True


def test_validator_missing_fields_duplicates_and_numeric_rules() -> None:
    mapping = {
        "Name": "name",
        "SKU": "default_code",
        "Price": "list_price",
        "Cost": "standard_price",
    }
    rows = [
        ParsedRow(row_number=2, data={"Name": None, "SKU": "A-1", "Price": 10.0, "Cost": 5.0}),
        ParsedRow(row_number=3, data={"Name": "Item B", "SKU": None, "Price": 10.0, "Cost": 5.0}),
        ParsedRow(row_number=4, data={"Name": "Item C", "SKU": "A-1", "Price": -2.0, "Cost": -1.0}),
        ParsedRow(row_number=5, data={"Name": "Item D", "SKU": "D-1", "Price": "N/A", "Cost": 15.0}),
        ParsedRow(row_number=6, data={"Name": "Item E", "SKU": "E-1", "Price": 10.0, "Cost": 12.0}),
    ]
    res = validate_rows(rows, mapping)
    assert res.is_valid is False
    assert res.error_rows == 4
    assert res.warning_rows == 1
    assert res.warning_count == 1
    messages = [i.message for i in res.issues]
    assert any("Missing required Product Name" in m for m in messages)
    assert any("Missing required SKU" in m for m in messages)
    assert any("Duplicate SKU 'A-1'" in m for m in messages)
    assert any("Sales Price must be greater than 0" in m for m in messages)
    assert any("Cost cannot be negative" in m for m in messages)
    assert any("invalid numeric value 'N/A'" in m for m in messages)
    assert any("negative profit margin" in m for m in messages)
