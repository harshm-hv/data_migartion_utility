"""Phase 2 unit tests for partner column mapping and local row validation."""

import pytest

from app.importer.parser import ParsedRow
from app.importer.partners import (
    PartnerMappingValidationError,
    suggest_partner_column_mappings,
    validate_confirmed_partner_mapping,
    validate_partner_rows,
)


def test_suggest_partner_mappings_and_mobile_never_auto_mapped() -> None:
    headers = [
        "Contact Name",
        "Company Type",
        "Role",
        "Email Address",
        "Phone",
        "Mobile",
        "Tax ID",
        "Country",
        "State",
        "Tags",
        "Unknown Custom Col",
    ]
    res = suggest_partner_column_mappings(headers)
    assert res.requires_confirmation is True
    assert res.missing_required_fields == []
    assert res.suggested_mapping["Contact Name"] == "name"
    assert res.suggested_mapping["Company Type"] == "company_type"
    assert res.suggested_mapping["Role"] == "partner_role"
    assert res.suggested_mapping["Email Address"] == "email"
    assert res.suggested_mapping["Phone"] == "phone"
    assert res.suggested_mapping["Tax ID"] == "vat"
    assert res.suggested_mapping["Country"] == "country_id"
    assert res.suggested_mapping["State"] == "state_id"
    assert res.suggested_mapping["Tags"] == "category_id"

    # Mobile must stay unmapped with a warning; unknown column never guessed
    assert res.suggested_mapping["Mobile"] is None
    assert res.suggested_mapping["Unknown Custom Col"] is None
    assert "Mobile" in res.unknown_columns
    assert "Unknown Custom Col" in res.unknown_columns
    assert any("Mobile" in w and "no 'mobile' field" in w for w in res.warnings)


def test_validate_confirmed_partner_mapping_rules() -> None:
    headers = ["Name", "Email", "Mobile", "Notes"]

    # Valid confirmation (Mobile left unmapped)
    ok = validate_confirmed_partner_mapping(
        headers,
        {"Name": "name", "Email": "email", "Mobile": None, "Notes": "comment"},
    )
    assert ok.requires_confirmation is False
    assert ok.unknown_columns == ["Mobile"]

    # Rejects unsupported 'mobile' target field
    with pytest.raises(PartnerMappingValidationError):
        validate_confirmed_partner_mapping(
            headers,
            {"Name": "name", "Email": "email", "Mobile": "mobile", "Notes": None},
        )

    # Rejects missing required 'name'
    with pytest.raises(PartnerMappingValidationError):
        validate_confirmed_partner_mapping(
            headers,
            {"Name": None, "Email": "email", "Mobile": None, "Notes": None},
        )

    # Rejects duplicate target field
    with pytest.raises(PartnerMappingValidationError):
        validate_confirmed_partner_mapping(
            headers,
            {"Name": "name", "Email": "name", "Mobile": None, "Notes": None},
        )


def test_validate_partner_rows_valid_international_phones_and_roles() -> None:
    mapping = {
        "Name": "name",
        "Type": "company_type",
        "Role": "partner_role",
        "Email": "email",
        "Phone": "phone",
        "VAT": "vat",
        "Ref": "ref",
    }
    rows = [
        ParsedRow(
            row_number=2,
            data={
                "Name": "Acme Corp",
                "Type": "Company",
                "Role": "Customer",
                "Email": "sales@acme.com",
                "Phone": "+91-98765-43210",
                "VAT": "27AABCU9603R1ZM",
                "Ref": "CUST-001",
            },
        ),
        ParsedRow(
            row_number=3,
            data={
                "Name": "Acme Corp",  # Same name alone must NOT be flagged as duplicate
                "Type": "Person",
                "Role": "Both",
                "Email": "john@beta.io",
                "Phone": "+1 (415) 555-0100 ext 12",
                "VAT": "27AABCU9603R1ZN",
                "Ref": "PART-002",
            },
        ),
    ]
    res = validate_partner_rows(rows, mapping)
    assert res.is_valid is True
    assert res.error_count == 0
    assert res.warning_count == 0


def test_validate_partner_rows_errors_duplicates_and_warnings() -> None:
    mapping = {
        "Name": "name",
        "Type": "company_type",
        "Role": "partner_role",
        "Email": "email",
        "Phone": "phone",
        "VAT": "vat",
        "Ref": "ref",
    }
    rows = [
        ParsedRow(
            row_number=2,
            data={
                "Name": "Alpha",
                "Type": "Company",
                "Role": "Vendor",
                "Email": "alpha@test.com",
                "Phone": "+91 22 4000 1000",
                "VAT": "VAT-1",
                "Ref": "REF-1",
            },
        ),
        ParsedRow(
            row_number=3,
            data={
                "Name": None,  # missing name
                "Type": "InvalidType",
                "Role": "InvalidRole",
                "Email": "not-an-email",
                "Phone": "N/A",
                "VAT": "vat-1",  # duplicate VAT (case-insensitive)
                "Ref": "REF-1",  # duplicate Ref
            },
        ),
        ParsedRow(
            row_number=4,
            data={
                "Name": "Beta",
                "Type": "Person",
                "Role": "Contact",
                "Email": "ALPHA@test.com",  # duplicate email (case-insensitive)
                "Phone": "123",  # too short
                "VAT": None,
                "Ref": None,
            },
        ),
        ParsedRow(
            row_number=5,
            data={
                "Name": "No Key Contact",
                "Type": "Person",
                "Role": "Contact",
                "Email": None,
                "Phone": None,
                "VAT": None,
                "Ref": None,
            },
        ),
    ]
    res = validate_partner_rows(rows, mapping)
    assert res.is_valid is False
    assert res.error_rows == 2  # rows 3 and 4
    assert res.warning_rows == 1  # row 5

    msgs = [i.message for i in res.issues]
    assert any("Missing required Contact Name" in m for m in msgs)
    assert any("Invalid Company Type" in m for m in msgs)
    assert any("Invalid partner role" in m for m in msgs)
    assert any("Invalid email format" in m for m in msgs)
    assert any("Invalid phone number 'N/A'" in m for m in msgs)
    assert any("Duplicate Tax ID / VAT" in m for m in msgs)
    assert any("Duplicate Reference 'REF-1'" in m for m in msgs)
    assert any("Duplicate Email 'ALPHA@test.com'" in m for m in msgs)
    assert any("No VAT, Reference, or Email provided" in m for m in msgs)
