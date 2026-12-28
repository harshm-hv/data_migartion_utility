"""Phase 1 tests for res.partner OdooClient methods and contact import schemas."""

import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.odoo.client import OdooAPIError, OdooClient
from app.schemas.imports import (
    ImportJobDetailResponse,
    ImportUploadResponse,
    MappingSuggestionResponse,
    PartnerRankFieldStatus,
    ValidationSummaryResponse,
)


def test_odoo_client_partner_reference_and_crud_methods() -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        model, method = parts[2], parts[3]
        body = json.loads(request.content.decode("utf-8"))
        calls.append((model, method, body))

        if model == "res.country" and method == "search_read":
            return httpx.Response(200, json=[{"id": 104, "name": "India", "code": "IN"}])
        if model == "res.country.state" and method == "search_read":
            return httpx.Response(
                200,
                json=[{"id": 594, "name": "Maharashtra", "code": "MH", "country_id": [104, "India"]}],
            )
        if model == "res.partner.category" and method == "search_read":
            return httpx.Response(
                200,
                json=[{"id": 3, "name": "VIP", "parent_id": False, "active": True}],
            )
        if model == "res.partner" and method == "search_read":
            return httpx.Response(
                200,
                json=[{"id": 42, "name": "Acme Corp", "email": "info@acme.test", "company_id": [1, "Co1"]}],
            )
        if model == "res.partner" and method == "create":
            return httpx.Response(200, json=[77])
        if model == "res.partner" and method == "write":
            return httpx.Response(200, json=True)
        return httpx.Response(404, json={"message": f"Unhandled {model}.{method}"})

    client = OdooClient(
        url="http://localhost:8069",
        db="odoo19_test",
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    countries = client.get_countries()
    assert countries == [{"id": 104, "name": "India", "code": "IN"}]

    states = client.get_states(country_id=104)
    assert len(states) == 1
    assert calls[-1][2]["domain"] == [["country_id", "=", 104]]

    tags = client.get_partner_categories()
    assert tags[0]["name"] == "VIP"

    partners = client.search_partners([["email", "=", "info@acme.test"]], company_id=1)
    assert partners[0]["id"] == 42
    assert calls[-1][2]["context"] == {"allowed_company_ids": [1]}

    new_id = client.create_partner({"name": "Beta LLC", "is_company": True}, company_id=3)
    assert new_id == 77
    assert calls[-1][2]["vals_list"] == [{"name": "Beta LLC", "is_company": True}]
    assert calls[-1][2]["context"] == {"allowed_company_ids": [3]}

    updated = client.write_partner(77, {"phone": "+919999999999"}, company_id=3)
    assert updated is True
    assert calls[-1][2]["ids"] == [77]
    assert calls[-1][2]["vals"] == {"phone": "+919999999999"}


def test_partner_rank_field_status_handles_writable_readonly_and_missing() -> None:
    # 1. Writable rank fields (standard Odoo 19 with account installed)
    def writable_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "customer_rank": {"string": "Customer Rank", "type": "integer", "readonly": False, "required": False},
                "supplier_rank": {"string": "Supplier Rank", "type": "integer", "readonly": False, "required": False},
            },
        )

    c1 = OdooClient("http://localhost:8069", "db", "key", transport=httpx.MockTransport(writable_handler))
    s1 = c1.get_partner_rank_field_status()
    assert s1["customer_rank"] == {"exists": True, "readonly": False, "writable": True, "type": "integer"}
    assert s1["supplier_rank"] == {"exists": True, "readonly": False, "writable": True, "type": "integer"}

    # 2. Readonly or missing rank fields (e.g., account module not installed)
    def partial_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "customer_rank": {"string": "Customer Rank", "type": "integer", "readonly": True, "required": False},
            },
        )

    c2 = OdooClient("http://localhost:8069", "db", "key", transport=httpx.MockTransport(partial_handler))
    s2 = c2.get_partner_rank_field_status()
    assert s2["customer_rank"]["writable"] is False
    assert s2["customer_rank"]["readonly"] is True
    assert s2["supplier_rank"] == {"exists": False, "readonly": True, "writable": False, "type": "integer" if False else None}


def test_create_partner_raises_on_api_error() -> None:
    def err_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"message": "Invalid field on res.partner"})

    client = OdooClient("http://localhost:8069", "db", "key", transport=httpx.MockTransport(err_handler))
    with pytest.raises(OdooAPIError) as exc_info:
        client.create_partner({"name": "Bad"}, company_id=1)
    assert exc_info.value.status_code == 422


def test_contact_and_product_schema_compatibility() -> None:
    base_mapping = MappingSuggestionResponse(
        suggested_mapping={"Name": "name"},
        unknown_columns=[],
        missing_required_fields=[],
    )
    base_val = ValidationSummaryResponse(
        is_valid=True,
        total_rows=1,
        valid_rows=1,
        error_rows=0,
        warning_rows=0,
        error_count=0,
        warning_count=0,
    )

    # Product import remains compatible without contact_role
    prod_resp = ImportUploadResponse(
        id="job-1",
        company_id=1,
        data_type="products",
        filename="products.xlsx",
        file_type="xlsx",
        status="uploaded",
        sheet_names=["Products"],
        selected_sheet="Products",
        headers=["Name"],
        row_count=1,
        sample_rows=[{"Name": "Mouse"}],
        mapping=base_mapping,
        validation=base_val,
        created_at="2026-12-24T00:00:00Z",
    )
    assert prod_resp.contact_role is None

    # Contact import supports all 4 roles
    for role in ("contact", "customer", "vendor", "both"):
        contact_detail = ImportJobDetailResponse(
            id="job-2",
            company_id=1,
            data_type="contacts",
            contact_role=role,
            filename="contacts.csv",
            file_type="csv",
            status="uploaded",
            sheet_names=[],
            headers=["Name"],
            row_count=1,
            sample_rows=[{"Name": "Acme"}],
            mapping=base_mapping,
            validation=base_val,
            created_at="2026-12-24T00:00:00Z",
            updated_at="2026-12-24T00:00:00Z",
        )
        assert contact_detail.contact_role == role

    with pytest.raises(ValidationError):
        ImportUploadResponse(
            id="job-3",
            company_id=1,
            data_type="contacts",
            contact_role="invalid_role",  # type: ignore[arg-type]
            filename="contacts.csv",
            file_type="csv",
            status="uploaded",
            sheet_names=[],
            headers=["Name"],
            row_count=1,
            sample_rows=[],
            mapping=base_mapping,
            validation=base_val,
            created_at="2026-12-24T00:00:00Z",
        )

    rank = PartnerRankFieldStatus(exists=True, readonly=False, writable=True, type="integer")
    assert rank.writable is True
