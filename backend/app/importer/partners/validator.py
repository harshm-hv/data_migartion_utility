"""Local spreadsheet row validation for Odoo 19 `res.partner`."""

from __future__ import annotations

import json
import re
from typing import Literal

from app.importer.parser import ParsedRow
from app.importer.validator import ValidationIssue, ValidationResult

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED_RE = re.compile(r"^[+\d\s().\-]+(?:\s*(?:ext\.?|x)\s*\d+)?$", re.IGNORECASE)

VALID_COMPANY_TYPES: frozenset[str] = frozenset({"person", "individual", "company"})
VALID_PARTNER_ROLES: frozenset[str] = frozenset({
    "contact",
    "customer",
    "vendor",
    "supplier",
    "both",
})


def _clean_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text != "" else None


def validate_partner_rows(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
) -> ValidationResult:
    """Validate partner spreadsheet rows for required fields, formats, roles, and duplicates."""
    field_to_col: dict[str, str] = {
        odoo_field: source_col
        for source_col, odoo_field in mapping.items()
        if odoo_field is not None
    }

    issues: list[ValidationIssue] = []
    error_row_numbers: set[int] = set()
    warning_row_numbers: set[int] = set()

    seen_vats: dict[str, int] = {}
    seen_refs: dict[str, int] = {}
    seen_emails: dict[str, int] = {}

    def add_issue(
        row: ParsedRow,
        field_name: str,
        key_val: str | None,
        severity: Literal["error", "warning"],
        message: str,
    ) -> None:
        issues.append(
            ValidationIssue(
                row_number=row.row_number,
                field=field_name,
                sku=key_val,
                severity=severity,
                message=message,
                raw_row_json=json.dumps(row.data, default=str),
            )
        )
        if severity == "error":
            error_row_numbers.add(row.row_number)
        else:
            warning_row_numbers.add(row.row_number)

    name_col = field_to_col.get("name")
    email_col = field_to_col.get("email")
    phone_col = field_to_col.get("phone")
    vat_col = field_to_col.get("vat")
    ref_col = field_to_col.get("ref")
    company_type_col = field_to_col.get("company_type")
    role_col = field_to_col.get("partner_role")

    for row in rows:
        vat_val = _clean_str(row.data.get(vat_col)) if vat_col else None
        ref_val = _clean_str(row.data.get(ref_col)) if ref_col else None
        email_val = _clean_str(row.data.get(email_col)) if email_col else None
        row_key = vat_val or ref_val or email_val

        # 1. Required Name
        if name_col is None:
            add_issue(row, "name", row_key, "error", "Contact Name column is not mapped.")
        else:
            name_val = _clean_str(row.data.get(name_col))
            if name_val is None:
                add_issue(row, "name", row_key, "error", "Missing required Contact Name ('name').")

        # 2. Email format
        if email_val is not None and not _EMAIL_RE.match(email_val):
            add_issue(
                row,
                "email",
                row_key,
                "error",
                f"Invalid email format '{email_val}'.",
            )

        # 3. Phone validation (permissive international formats)
        if phone_col is not None:
            phone_val = _clean_str(row.data.get(phone_col))
            if phone_val is not None:
                digits_count = sum(ch.isdigit() for ch in phone_val)
                if not _PHONE_ALLOWED_RE.match(phone_val) or digits_count < 5:
                    add_issue(
                        row,
                        "phone",
                        row_key,
                        "error",
                        f"Invalid phone number '{phone_val}'.",
                    )

        # 4. Company Type validation
        if company_type_col is not None:
            ct_val = _clean_str(row.data.get(company_type_col))
            if ct_val is not None and ct_val.lower() not in VALID_COMPANY_TYPES:
                add_issue(
                    row,
                    "company_type",
                    row_key,
                    "error",
                    f"Invalid Company Type '{ct_val}'. Expected Person or Company.",
                )

        # 5. Contact / Customer / Vendor / Both role validation
        if role_col is not None:
            role_val = _clean_str(row.data.get(role_col))
            if role_val is not None and role_val.lower() not in VALID_PARTNER_ROLES:
                add_issue(
                    row,
                    "partner_role",
                    row_key,
                    "error",
                    f"Invalid partner role '{role_val}'. Expected Contact, Customer, Vendor, or Both.",
                )

        # 6. Duplicate detection within spreadsheet: VAT -> Ref -> Email (never name alone)
        if vat_val is not None:
            norm_vat = vat_val.upper()
            if norm_vat in seen_vats:
                add_issue(
                    row,
                    "vat",
                    vat_val,
                    "error",
                    f"Duplicate Tax ID / VAT '{vat_val}' (first seen at row {seen_vats[norm_vat]}).",
                )
            else:
                seen_vats[norm_vat] = row.row_number

        if ref_val is not None:
            if ref_val in seen_refs:
                add_issue(
                    row,
                    "ref",
                    ref_val,
                    "error",
                    f"Duplicate Reference '{ref_val}' (first seen at row {seen_refs[ref_val]}).",
                )
            else:
                seen_refs[ref_val] = row.row_number

        if email_val is not None:
            norm_email = email_val.lower()
            if norm_email in seen_emails:
                add_issue(
                    row,
                    "email",
                    email_val,
                    "error",
                    f"Duplicate Email '{email_val}' (first seen at row {seen_emails[norm_email]}).",
                )
            else:
                seen_emails[norm_email] = row.row_number

        if vat_val is None and ref_val is None and email_val is None:
            add_issue(
                row,
                "matching_key",
                None,
                "warning",
                "No VAT, Reference, or Email provided; row will not match existing Odoo contacts by unique key.",
            )

    error_count = sum(1 for i in issues if i.severity == "error")
    warning_count = sum(1 for i in issues if i.severity == "warning")
    valid_rows = len(rows) - len(error_row_numbers)

    return ValidationResult(
        total_rows=len(rows),
        valid_rows=valid_rows,
        error_rows=len(error_row_numbers),
        warning_rows=len(warning_row_numbers),
        error_count=error_count,
        warning_count=warning_count,
        issues=issues,
    )
