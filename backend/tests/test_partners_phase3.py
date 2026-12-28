"""Phase 3 tests for partner Odoo reference validation, company safety, and dry run."""

import json
from typing import Any

import httpx

from app.importer.parser import ParsedRow
from app.importer.partners import run_partner_dry_run, validate_partners_with_odoo
from app.odoo.client import OdooClient


class MockOdooPartnerState:
    """In-memory read-only Odoo 19 JSON-2 responder for partner Phase 3 tests."""

    def __init__(
        self,
        partners: list[dict[str, Any]] | None = None,
        rank_writable: bool = True,
    ) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.countries = [
            {"id": 104, "name": "India", "code": "IN"},
            {"id": 233, "name": "United States", "code": "US"},
        ]
        self.states = [
            {"id": 594, "name": "Maharashtra", "code": "MH", "country_id": [104, "India"]},
            {"id": 13, "name": "California", "code": "CA", "country_id": [233, "United States"]},
            # Ambiguous code 'KA' across two countries if country omitted
            {"id": 600, "name": "Karnataka", "code": "KA", "country_id": [104, "India"]},
            {"id": 601, "name": "Kandahar", "code": "KA", "country_id": [999, "Other"]},
        ]
        self.tags = [
            {"id": 10, "name": "VIP", "parent_id": False, "active": True},
            {"id": 11, "name": "Wholesale", "parent_id": False, "active": True},
        ]
        self.partners: list[dict[str, Any]] = list(partners or [])
        self.rank_writable = rank_writable

    def handler(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        model, method = parts[2], parts[3]
        body = json.loads(request.content.decode("utf-8"))
        self.calls.append((model, method, body))

        if method in ("create", "write", "unlink"):
            return httpx.Response(500, json={"message": f"Unexpected write call {method}"})

        if model == "res.country" and method == "search_read":
            return httpx.Response(200, json=self.countries)
        if model == "res.country.state" and method == "search_read":
            return httpx.Response(200, json=self.states)
        if model == "res.partner.category" and method == "search_read":
            return httpx.Response(200, json=self.tags)
        if model == "res.partner" and method == "fields_get":
            if self.rank_writable:
                return httpx.Response(
                    200,
                    json={
                        "customer_rank": {"string": "Customer Rank", "type": "integer", "readonly": False},
                        "supplier_rank": {"string": "Supplier Rank", "type": "integer", "readonly": False},
                    },
                )
            return httpx.Response(200, json={})
        if model == "res.partner" and method == "search_read":
            domain = body.get("domain", [])
            # Return companies for parent_id lookup or matching partners for VAT/Ref/Email
            if ["is_company", "=", True] in domain:
                return httpx.Response(
                    200,
                    json=[p for p in self.partners if p.get("is_company")],
                )
            return httpx.Response(200, json=self.partners)
        return httpx.Response(404, json={"message": f"Unhandled {model}.{method}"})


BASE_MAPPING = {
    "Name": "name",
    "Type": "company_type",
    "Role": "partner_role",
    "Email": "email",
    "Phone": "phone",
    "VAT": "vat",
    "Ref": "ref",
    "Country": "country_id",
    "State": "state_id",
    "Tags": "category_id",
    "Parent": "parent_id",
}


def test_valid_references_parent_resolution_and_dry_run_read_only() -> None:
    state = MockOdooPartnerState(
        partners=[
            {
                "id": 200,
                "name": "Existing Parent Co",
                "is_company": True,
                "vat": "VAT-PARENT",
                "ref": "P-200",
                "email": "parent@co.test",
                "company_id": [1, "Company One"],
            },
            {
                "id": 201,
                "name": "Same Name Only",
                "is_company": False,
                "vat": "VAT-DIFF",
                "ref": "R-DIFF",
                "email": "diff@co.test",
                "company_id": [1, "Company One"],
            },
        ]
    )
    client = OdooClient("http://localhost:8069", "db", "key", transport=httpx.MockTransport(state.handler))

    rows = [
        # New Company (Pass 1 parent for row 3)
        ParsedRow(
            row_number=2,
            data={
                "Name": "New Parent Corp",
                "Type": "Company",
                "Role": "Both",
                "Email": "info@newparent.com",
                "Phone": "+91-9876543210",
                "VAT": "VAT-NEW-1",
                "Ref": "REF-NEW-1",
                "Country": "IN",
                "State": "Maharashtra",
                "Tags": "VIP, Wholesale",
                "Parent": None,
            },
        ),
        # New Child Contact referencing New Parent Corp in same file
        ParsedRow(
            row_number=3,
            data={
                "Name": "Same Name Only",  # Matches ID 201 by name ONLY -> must CREATE, not update
                "Type": "Person",
                "Role": "Customer",
                "Email": "child@newparent.com",
                "Phone": "+1 415 555 0100",
                "VAT": "VAT-CHILD-1",
                "Ref": "REF-CHILD-1",
                "Country": "United States",
                "State": "CA",
                "Tags": "VIP",
                "Parent": "New Parent Corp",
            },
        ),
        # Update existing partner matched by VAT (blank Phone & Tags preserved)
        ParsedRow(
            row_number=4,
            data={
                "Name": "Existing Parent Co Updated",
                "Type": "Company",
                "Role": "Vendor",
                "Email": None,
                "Phone": None,
                "VAT": "vat-parent",
                "Ref": None,
                "Country": None,
                "State": None,
                "Tags": None,
                "Parent": None,
            },
        ),
    ]

    val = validate_partners_with_odoo(rows, BASE_MAPPING, company_id=1, odoo_client=client)
    assert val.is_valid is True
    assert val.error_count == 0

    state.calls.clear()
    dry = run_partner_dry_run(rows, BASE_MAPPING, company_id=1, odoo_client=client)
    assert dry.total_rows == 3
    assert dry.create_count == 2
    assert dry.update_count == 1
    assert dry.skip_count == 0
    assert dry.error_count == 0

    by_row = {i.row_number: i for i in dry.items}
    assert by_row[2].action == "CREATE"
    assert by_row[2].fields_to_apply["country_id"] == 104
    assert by_row[2].fields_to_apply["state_id"] == 594
    assert by_row[2].fields_to_apply["category_id"] == [(6, 0, [10, 11])]
    assert by_row[2].fields_to_apply["customer_rank"] == 1
    assert by_row[2].fields_to_apply["supplier_rank"] == 1
    assert by_row[2].fields_to_apply["company_id"] == 1

    assert by_row[3].action == "CREATE"
    assert by_row[3].fields_to_apply["parent_id"] == "pending:New Parent Corp"
    assert by_row[3].fields_to_apply["state_id"] == 13

    assert by_row[4].action == "UPDATE"
    assert by_row[4].matched_odoo_id == 200
    assert "phone" not in by_row[4].fields_to_apply  # Blank cell preserved
    assert "email" not in by_row[4].fields_to_apply

    # Confirm zero write calls during dry run
    assert all(method in ("search_read", "fields_get") for _, method, _ in state.calls)


def test_invalid_references_company_safety_and_ambiguous_matches() -> None:
    state = MockOdooPartnerState(
        partners=[
            {
                "id": 301,
                "name": "Shared Contact",
                "is_company": False,
                "vat": "VAT-SHARED",
                "company_id": False,
            },
            {
                "id": 302,
                "name": "Other Co Contact",
                "is_company": False,
                "ref": "REF-OTHER",
                "company_id": [2, "Company Two"],
            },
            {
                "id": 303,
                "name": "Dup Email A",
                "is_company": False,
                "email": "dup@co.test",
                "company_id": [1, "Company One"],
            },
            {
                "id": 304,
                "name": "Dup Email B",
                "is_company": False,
                "email": "dup@co.test",
                "company_id": [1, "Company One"],
            },
        ]
    )
    client = OdooClient("http://localhost:8069", "db", "key", transport=httpx.MockTransport(state.handler))

    rows = [
        # Shared contact -> SKIP
        ParsedRow(row_number=2, data={"Name": "Shared", "VAT": "VAT-SHARED"}),
        # Other company contact -> SKIP
        ParsedRow(row_number=3, data={"Name": "Other", "Ref": "REF-OTHER"}),
        # Ambiguous email match -> SKIP
        ParsedRow(row_number=4, data={"Name": "Ambig", "Email": "dup@co.test"}),
        # Invalid country, wrong state for country, missing tag, missing parent -> ERROR
        ParsedRow(
            row_number=5,
            data={
                "Name": "Bad Refs",
                "VAT": "VAT-BAD",
                "Country": "United States",
                "State": "Maharashtra",  # belongs to India, not US
                "Tags": "NonExistentTag",
                "Parent": "Ghost Parent",
            },
        ),
        # Ambiguous state without country -> ERROR
        ParsedRow(
            row_number=6,
            data={
                "Name": "Ambig State",
                "VAT": "VAT-AMBIG-ST",
                "State": "KA",
            },
        ),
    ]

    dry = run_partner_dry_run(rows, BASE_MAPPING, company_id=1, odoo_client=client)
    assert dry.skip_count == 3
    assert dry.error_count == 2

    by_row = {i.row_number: i for i in dry.items}
    assert by_row[2].action == "SKIP"
    assert "Shared contact" in by_row[2].reason
    assert by_row[3].action == "SKIP"
    assert "another company" in by_row[3].reason
    assert by_row[4].action == "SKIP"
    assert "Ambiguous match" in by_row[4].reason
    assert by_row[5].action == "ERROR"
    assert "does not belong to the specified country" in by_row[5].reason
    assert "NonExistentTag" in by_row[5].reason
    assert "Ghost Parent" in by_row[5].reason
    assert by_row[6].action == "ERROR"
    assert "Ambiguous state" in by_row[6].reason


def test_non_writable_rank_fields_produce_warning_without_blocking() -> None:
    state = MockOdooPartnerState(rank_writable=False)
    client = OdooClient("http://localhost:8069", "db", "key", transport=httpx.MockTransport(state.handler))

    rows = [
        ParsedRow(
            row_number=2,
            data={
                "Name": "Customer Without Account",
                "Type": "Company",
                "Role": "Customer",
                "VAT": "VAT-CUST-1",
            },
        )
    ]

    dry = run_partner_dry_run(rows, BASE_MAPPING, company_id=1, odoo_client=client)
    assert dry.warning_count == 1
    assert dry.error_count == 0
    item = dry.items[0]
    assert item.action == "WARNING"
    assert "customer_rank" not in item.fields_to_apply
    assert any("customer_rank" in w for w in item.warnings)
