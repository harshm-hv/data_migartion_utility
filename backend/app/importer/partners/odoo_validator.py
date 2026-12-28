"""Odoo 19 reference validation, duplicate detection, and read-only dry-run for `res.partner`."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from app.importer.parser import ParsedRow
from app.importer.partners.validator import validate_partner_rows
from app.importer.validator import ValidationIssue, ValidationResult
from app.odoo.client import OdooClient


@dataclass
class PartnerDryRunItem:
    """Row-level classification produced by partner dry run."""

    row_number: int
    action: Literal["CREATE", "UPDATE", "SKIP", "WARNING", "ERROR"]
    partner_name: str | None
    matching_key: str | None
    matched_odoo_id: int | None
    matched_odoo_name: str | None
    selected_company_id: int
    reason: str
    warnings: list[str] = field(default_factory=list)
    fields_to_apply: dict[str, Any] = field(default_factory=dict)


@dataclass
class PartnerDryRunSummary:
    """Aggregated counts and row-level results for partner dry run."""

    selected_company_id: int
    total_rows: int
    create_count: int
    update_count: int
    skip_count: int
    warning_count: int
    error_count: int
    items: list[PartnerDryRunItem] = field(default_factory=list)


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text != "" else None


def _extract_company_id(odoo_record: dict[str, Any]) -> int | None:
    raw = odoo_record.get("company_id")
    if raw is False or raw is None:
        return None
    if isinstance(raw, (list, tuple)) and len(raw) >= 1:
        return int(raw[0])
    if isinstance(raw, int):
        return raw
    return None


def _build_field_to_col(mapping: dict[str, str | None]) -> dict[str, str]:
    return {
        odoo_field: source_col
        for source_col, odoo_field in mapping.items()
        if odoo_field is not None
    }


def _build_or_domain(clauses: list[list[Any]]) -> list[Any]:
    """Combine multiple search leaf clauses with Odoo polish-notation '|' operators."""
    if not clauses:
        return []
    if len(clauses) == 1:
        return [clauses[0]]
    return ["|"] * (len(clauses) - 1) + clauses


class _PartnerReferenceLookup:
    """Case-insensitive resolver for `res.country`, `res.country.state`, tags, and `parent_id`."""

    def __init__(
        self,
        countries: list[dict[str, Any]],
        states: list[dict[str, Any]],
        tags: list[dict[str, Any]],
        odoo_companies: list[dict[str, Any]],
        pending_file_companies: set[str],
    ) -> None:
        self._country_by_name: dict[str, int] = {}
        self._country_by_code: dict[str, int] = {}
        for c in countries:
            cid = int(c["id"])
            name = str(c.get("name") or "").strip().lower()
            code = str(c.get("code") or "").strip().lower()
            if name:
                self._country_by_name[name] = cid
            if code:
                self._country_by_code[code] = cid

        self._states: list[dict[str, Any]] = []
        for s in states:
            c_raw = s.get("country_id")
            c_id = int(c_raw[0]) if isinstance(c_raw, (list, tuple)) and c_raw else None
            self._states.append(
                {
                    "id": int(s["id"]),
                    "name": str(s.get("name") or "").strip().lower(),
                    "code": str(s.get("code") or "").strip().lower(),
                    "country_id": c_id,
                }
            )

        self._tags_by_name: dict[str, list[int]] = {}
        for t in tags:
            if t.get("active") is False:
                continue
            tname = str(t.get("name") or "").strip().lower()
            if tname:
                self._tags_by_name.setdefault(tname, []).append(int(t["id"]))

        self._parent_by_name: dict[str, list[int]] = {}
        for p in odoo_companies:
            pname = str(p.get("name") or "").strip().lower()
            if pname:
                self._parent_by_name.setdefault(pname, []).append(int(p["id"]))

        self._pending_file_companies = pending_file_companies

    def resolve_country(self, raw_value: Any) -> tuple[int | None, str | None]:
        raw_str = _clean_str(raw_value)
        if raw_str is None:
            return None, None
        key = raw_str.lower()
        cid = self._country_by_name.get(key) or self._country_by_code.get(key)
        if cid is None:
            return None, f"Country '{raw_str}' was not found in Odoo."
        return cid, None

    def resolve_state(
        self,
        raw_value: Any,
        country_id: int | None,
    ) -> tuple[int | None, str | None]:
        raw_str = _clean_str(raw_value)
        if raw_str is None:
            return None, None
        key = raw_str.lower()

        candidates = [
            s for s in self._states if s["name"] == key or s["code"] == key
        ]
        if country_id is not None:
            scoped = [s for s in candidates if s["country_id"] == country_id]
            if len(scoped) == 1:
                return scoped[0]["id"], None
            if len(scoped) > 1:
                return None, f"Ambiguous state '{raw_str}' matches multiple states in the selected country."
            if candidates:
                return None, f"State '{raw_str}' does not belong to the specified country."
            return None, f"State '{raw_str}' was not found in Odoo."

        if len(candidates) == 1:
            return candidates[0]["id"], None
        if len(candidates) > 1:
            return None, f"Ambiguous state '{raw_str}' matches multiple countries in Odoo; specify Country."
        return None, f"State '{raw_str}' was not found in Odoo."

    def resolve_tags(self, raw_value: Any) -> tuple[list[int] | None, str | None]:
        raw_str = _clean_str(raw_value)
        if raw_str is None:
            return None, None
        tag_names = [part.strip() for part in raw_str.split(",") if part.strip()]
        if not tag_names:
            return None, None

        resolved_ids: list[int] = []
        for tname in tag_names:
            matches = self._tags_by_name.get(tname.lower(), [])
            if len(matches) == 1:
                if matches[0] not in resolved_ids:
                    resolved_ids.append(matches[0])
            elif len(matches) > 1:
                return None, f"Ambiguous partner tag '{tname}' matches {len(matches)} Odoo tags."
            else:
                return None, f"Partner tag '{tname}' was not found in Odoo."
        return resolved_ids, None

    def resolve_parent(self, raw_value: Any) -> tuple[int | str | None, str | None]:
        raw_str = _clean_str(raw_value)
        if raw_str is None:
            return None, None
        key = raw_str.lower()
        matches = self._parent_by_name.get(key, [])
        if len(matches) == 1:
            return matches[0], None
        if len(matches) > 1:
            return None, f"Ambiguous parent company '{raw_str}' matches {len(matches)} Odoo companies."
        if key in self._pending_file_companies:
            return f"pending:{raw_str}", None
        return None, f"Parent company '{raw_str}' was not found in Odoo."


def _fetch_existing_partners_by_keys(
    rows: list[ParsedRow],
    field_to_col: dict[str, str],
    odoo_client: OdooClient,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Fetch existing `res.partner` records matching any VAT, Ref, or Email in the file."""
    vat_col = field_to_col.get("vat")
    ref_col = field_to_col.get("ref")
    email_col = field_to_col.get("email")

    vats: list[str] = []
    refs: list[str] = []
    emails: list[str] = []
    for row in rows:
        if vat_col and (v := _clean_str(row.data.get(vat_col))):
            vats.append(v)
        if ref_col and (r := _clean_str(row.data.get(ref_col))):
            refs.append(r)
        if email_col and (e := _clean_str(row.data.get(email_col))):
            emails.append(e)

    clauses: list[list[Any]] = []
    for v in dict.fromkeys(vats):
        clauses.append(["vat", "=ilike", v])
    if refs:
        clauses.append(["ref", "in", list(dict.fromkeys(refs))])
    for e in dict.fromkeys(emails):
        clauses.append(["email", "=ilike", e])

    by_vat: dict[str, list[dict[str, Any]]] = {}
    by_ref: dict[str, list[dict[str, Any]]] = {}
    by_email: dict[str, list[dict[str, Any]]] = {}

    if not clauses:
        return by_vat, by_ref, by_email

    existing = odoo_client.search_partners(_build_or_domain(clauses))
    for p in existing:
        if pv := _clean_str(p.get("vat")):
            by_vat.setdefault(pv.upper(), []).append(p)
        if pr := _clean_str(p.get("ref")):
            by_ref.setdefault(pr, []).append(p)
        if pe := _clean_str(p.get("email")):
            by_email.setdefault(pe.lower(), []).append(p)

    return by_vat, by_ref, by_email


def _match_partner_by_priority(
    vat_val: str | None,
    ref_val: str | None,
    email_val: str | None,
    by_vat: dict[str, list[dict[str, Any]]],
    by_ref: dict[str, list[dict[str, Any]]],
    by_email: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], str | None]:
    """Match existing partner using approved priority: VAT -> Ref -> Email (never name alone)."""
    if vat_val and vat_val.upper() in by_vat:
        return by_vat[vat_val.upper()], f"VAT '{vat_val}'"
    if ref_val and ref_val in by_ref:
        return by_ref[ref_val], f"Ref '{ref_val}'"
    if email_val and email_val.lower() in by_email:
        return by_email[email_val.lower()], f"Email '{email_val}'"
    return [], None


def _prepare_partner_values(
    row: ParsedRow,
    field_to_col: dict[str, str],
    lookup: _PartnerReferenceLookup,
    rank_status: dict[str, dict[str, Any]],
    default_role: str | None,
) -> tuple[dict[str, Any], list[tuple[str, str]], list[tuple[str, str]]]:
    """Build Odoo 19 `res.partner` values (omitting blanks), errors, and warnings."""
    values: dict[str, Any] = {}
    errors: list[tuple[str, str]] = []
    warnings: list[tuple[str, str]] = []

    # Resolve Country before State so State can validate against Country
    resolved_country_id: int | None = None
    country_col = field_to_col.get("country_id")
    if country_col:
        raw_country = _clean_str(row.data.get(country_col))
        if raw_country is not None:
            cid, err = lookup.resolve_country(raw_country)
            if err:
                errors.append(("country_id", err))
            elif cid is not None:
                resolved_country_id = cid
                values["country_id"] = cid

    state_col = field_to_col.get("state_id")
    if state_col:
        raw_state = _clean_str(row.data.get(state_col))
        if raw_state is not None:
            sid, err = lookup.resolve_state(raw_state, resolved_country_id)
            if err:
                errors.append(("state_id", err))
            elif sid is not None:
                values["state_id"] = sid

    tags_col = field_to_col.get("category_id")
    if tags_col:
        raw_tags = _clean_str(row.data.get(tags_col))
        if raw_tags is not None:
            tag_ids, err = lookup.resolve_tags(raw_tags)
            if err:
                errors.append(("category_id", err))
            elif tag_ids is not None:
                values["category_id"] = [(6, 0, tag_ids)]

    parent_col = field_to_col.get("parent_id")
    if parent_col:
        raw_parent = _clean_str(row.data.get(parent_col))
        if raw_parent is not None:
            pid, err = lookup.resolve_parent(raw_parent)
            if err:
                errors.append(("parent_id", err))
            elif pid is not None:
                values["parent_id"] = pid

    ct_col = field_to_col.get("company_type")
    if ct_col:
        raw_ct = _clean_str(row.data.get(ct_col))
        if raw_ct is not None:
            ct_lower = raw_ct.lower()
            if ct_lower == "company":
                values["is_company"] = True
            elif ct_lower in ("person", "individual"):
                values["is_company"] = False

    # Role -> customer_rank / supplier_rank (only when writable via fields_get)
    role_col = field_to_col.get("partner_role")
    raw_role = _clean_str(row.data.get(role_col)) if role_col else None
    effective_role = (raw_role or default_role or "").strip().lower()
    if effective_role:
        cust_writable = bool(rank_status.get("customer_rank", {}).get("writable"))
        supp_writable = bool(rank_status.get("supplier_rank", {}).get("writable"))
        wants_cust = effective_role in ("customer", "both")
        wants_supp = effective_role in ("vendor", "supplier", "both")

        if effective_role == "contact":
            if cust_writable:
                values["customer_rank"] = 0
            if supp_writable:
                values["supplier_rank"] = 0
        else:
            if wants_cust:
                if cust_writable:
                    values["customer_rank"] = 1
                else:
                    warnings.append(
                        (
                            "customer_rank",
                            "Odoo field 'customer_rank' is unavailable or readonly; customer rank will not be set.",
                        )
                    )
            if wants_supp:
                if supp_writable:
                    values["supplier_rank"] = 1
                else:
                    warnings.append(
                        (
                            "supplier_rank",
                            "Odoo field 'supplier_rank' is unavailable or readonly; vendor rank will not be set.",
                        )
                    )

    # Simple string fields (preserving blank cells on updates)
    for simple_field in ("name", "email", "phone", "street", "street2", "city", "zip", "vat", "ref", "comment"):
        col = field_to_col.get(simple_field)
        if col:
            val = _clean_str(row.data.get(col))
            if val is not None:
                values[simple_field] = val

    return values, errors, warnings


def _collect_pending_file_companies(
    rows: list[ParsedRow],
    field_to_col: dict[str, str],
) -> set[str]:
    name_col = field_to_col.get("name")
    ct_col = field_to_col.get("company_type")
    if not name_col or not ct_col:
        return set()
    companies: set[str] = set()
    for row in rows:
        ct_val = _clean_str(row.data.get(ct_col))
        name_val = _clean_str(row.data.get(name_col))
        if ct_val and ct_val.lower() == "company" and name_val:
            companies.add(name_val.lower())
    return companies


def _fetch_reference_context(
    rows: list[ParsedRow],
    field_to_col: dict[str, str],
    odoo_client: OdooClient,
) -> tuple[
    _PartnerReferenceLookup,
    dict[str, dict[str, Any]],
    dict[str, list[dict[str, Any]]],
    dict[str, list[dict[str, Any]]],
    dict[str, list[dict[str, Any]]],
]:
    countries = odoo_client.get_countries()
    states = odoo_client.get_states()
    tags = odoo_client.get_partner_categories()
    rank_status = odoo_client.get_partner_rank_field_status()

    parent_col = field_to_col.get("parent_id")
    parent_names: list[str] = []
    if parent_col:
        for r in rows:
            if p := _clean_str(r.data.get(parent_col)):
                parent_names.append(p)

    odoo_companies: list[dict[str, Any]] = []
    if parent_names:
        odoo_companies = odoo_client.search_partners(
            [["is_company", "=", True], ["name", "in", list(dict.fromkeys(parent_names))]],
            fields=["id", "name", "company_id"],
        )

    pending_companies = _collect_pending_file_companies(rows, field_to_col)
    lookup = _PartnerReferenceLookup(
        countries=countries,
        states=states,
        tags=tags,
        odoo_companies=odoo_companies,
        pending_file_companies=pending_companies,
    )
    by_vat, by_ref, by_email = _fetch_existing_partners_by_keys(rows, field_to_col, odoo_client)
    return lookup, rank_status, by_vat, by_ref, by_email


def validate_partners_with_odoo(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
    company_id: int,
    odoo_client: OdooClient,
    default_role: str | None = None,
) -> ValidationResult:
    """Validate partner rows locally and against live Odoo 19 references & company rules."""
    local_result = validate_partner_rows(rows, mapping)
    issues: list[ValidationIssue] = list(local_result.issues)

    field_to_col = _build_field_to_col(mapping)
    vat_col = field_to_col.get("vat")
    ref_col = field_to_col.get("ref")
    email_col = field_to_col.get("email")

    lookup, rank_status, by_vat, by_ref, by_email = _fetch_reference_context(
        rows, field_to_col, odoo_client
    )

    error_rows = {i.row_number for i in issues if i.severity == "error"}
    warning_rows = {i.row_number for i in issues if i.severity == "warning"}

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
            error_rows.add(row.row_number)
        else:
            warning_rows.add(row.row_number)

    for row in rows:
        vat_val = _clean_str(row.data.get(vat_col)) if vat_col else None
        ref_val = _clean_str(row.data.get(ref_col)) if ref_col else None
        email_val = _clean_str(row.data.get(email_col)) if email_col else None
        row_key = vat_val or ref_val or email_val

        _, ref_errors, ref_warnings = _prepare_partner_values(
            row, field_to_col, lookup, rank_status, default_role
        )
        for f_name, msg in ref_errors:
            add_issue(row, f_name, row_key, "error", msg)
        for f_name, msg in ref_warnings:
            add_issue(row, f_name, row_key, "warning", msg)

        matched_list, match_source = _match_partner_by_priority(
            vat_val, ref_val, email_val, by_vat, by_ref, by_email
        )
        if len(matched_list) > 1:
            add_issue(
                row,
                "matching_key",
                row_key,
                "warning",
                f"Ambiguous match: {len(matched_list)} Odoo contacts match {match_source}; update blocked.",
            )
        elif len(matched_list) == 1:
            matched = matched_list[0]
            prod_company_id = _extract_company_id(matched)
            if prod_company_id is None:
                add_issue(
                    row,
                    "company_id",
                    row_key,
                    "warning",
                    f"Shared contact (company_id=False) matched via {match_source}; update is blocked.",
                )
            elif prod_company_id != company_id:
                add_issue(
                    row,
                    "company_id",
                    row_key,
                    "warning",
                    f"Contact matched via {match_source} belongs to another company (ID {prod_company_id}); update is blocked.",
                )

    error_count = sum(1 for i in issues if i.severity == "error")
    warning_count = sum(1 for i in issues if i.severity == "warning")
    return ValidationResult(
        total_rows=len(rows),
        valid_rows=len(rows) - len(error_rows),
        error_rows=len(error_rows),
        warning_rows=len(warning_rows),
        error_count=error_count,
        warning_count=warning_count,
        issues=issues,
    )


def run_partner_dry_run(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
    company_id: int,
    odoo_client: OdooClient,
    default_role: str | None = None,
) -> PartnerDryRunSummary:
    """Perform a read-only dry run for `res.partner` and classify every row."""
    local_result = validate_partner_rows(rows, mapping)
    local_errors_by_row: dict[int, list[str]] = {}
    local_warnings_by_row: dict[int, list[str]] = {}
    for issue in local_result.issues:
        if issue.severity == "error":
            local_errors_by_row.setdefault(issue.row_number, []).append(issue.message)
        else:
            local_warnings_by_row.setdefault(issue.row_number, []).append(issue.message)

    field_to_col = _build_field_to_col(mapping)
    name_col = field_to_col.get("name")
    vat_col = field_to_col.get("vat")
    ref_col = field_to_col.get("ref")
    email_col = field_to_col.get("email")

    lookup, rank_status, by_vat, by_ref, by_email = _fetch_reference_context(
        rows, field_to_col, odoo_client
    )

    items: list[PartnerDryRunItem] = []
    create_count = 0
    update_count = 0
    skip_count = 0
    warning_count = 0
    error_count = 0

    for row in rows:
        partner_name = _clean_str(row.data.get(name_col)) if name_col else None
        vat_val = _clean_str(row.data.get(vat_col)) if vat_col else None
        ref_val = _clean_str(row.data.get(ref_col)) if ref_col else None
        email_val = _clean_str(row.data.get(email_col)) if email_col else None
        row_key = vat_val or ref_val or email_val

        values, ref_errors, ref_warnings = _prepare_partner_values(
            row, field_to_col, lookup, rank_status, default_role
        )
        row_errors = list(local_errors_by_row.get(row.row_number, []))
        row_errors.extend(msg for _, msg in ref_errors)

        row_warnings = list(local_warnings_by_row.get(row.row_number, []))
        row_warnings.extend(msg for _, msg in ref_warnings)

        if row_errors:
            error_count += 1
            items.append(
                PartnerDryRunItem(
                    row_number=row.row_number,
                    action="ERROR",
                    partner_name=partner_name,
                    matching_key=row_key,
                    matched_odoo_id=None,
                    matched_odoo_name=None,
                    selected_company_id=company_id,
                    reason="; ".join(row_errors),
                    fields_to_apply={},
                )
            )
            continue

        matched_list, match_source = _match_partner_by_priority(
            vat_val, ref_val, email_val, by_vat, by_ref, by_email
        )

        if not matched_list:
            create_fields = {**values, "company_id": company_id}
            if row_warnings:
                warning_count += 1
                items.append(
                    PartnerDryRunItem(
                        row_number=row.row_number,
                        action="WARNING",
                        partner_name=partner_name,
                        matching_key=row_key,
                        matched_odoo_id=None,
                        matched_odoo_name=None,
                        selected_company_id=company_id,
                        reason=f"Eligible for CREATE with warning(s): {'; '.join(row_warnings)}",
                        warnings=row_warnings,
                        fields_to_apply=create_fields,
                    )
                )
            else:
                create_count += 1
                items.append(
                    PartnerDryRunItem(
                        row_number=row.row_number,
                        action="CREATE",
                        partner_name=partner_name,
                        matching_key=row_key,
                        matched_odoo_id=None,
                        matched_odoo_name=None,
                        selected_company_id=company_id,
                        reason=f"New contact; will be created under company {company_id}.",
                        fields_to_apply=create_fields,
                    )
                )
            continue

        if len(matched_list) > 1:
            skip_count += 1
            items.append(
                PartnerDryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    partner_name=partner_name,
                    matching_key=row_key,
                    matched_odoo_id=None,
                    matched_odoo_name=None,
                    selected_company_id=company_id,
                    reason=f"Ambiguous match on {match_source} ({len(matched_list)} Odoo contacts); skipped.",
                    fields_to_apply={},
                )
            )
            continue

        matched = matched_list[0]
        matched_id = int(matched["id"])
        matched_name = str(matched.get("name") or "")
        prod_company_id = _extract_company_id(matched)

        if prod_company_id is None:
            skip_count += 1
            items.append(
                PartnerDryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    partner_name=partner_name,
                    matching_key=row_key,
                    matched_odoo_id=matched_id,
                    matched_odoo_name=matched_name,
                    selected_company_id=company_id,
                    reason=f"Shared contact (company_id=False) matched via {match_source}; update blocked.",
                    fields_to_apply={},
                )
            )
        elif prod_company_id != company_id:
            skip_count += 1
            items.append(
                PartnerDryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    partner_name=partner_name,
                    matching_key=row_key,
                    matched_odoo_id=matched_id,
                    matched_odoo_name=matched_name,
                    selected_company_id=company_id,
                    reason=f"Contact belongs to another company (ID {prod_company_id}); update blocked.",
                    fields_to_apply={},
                )
            )
        elif row_warnings:
            warning_count += 1
            items.append(
                PartnerDryRunItem(
                    row_number=row.row_number,
                    action="WARNING",
                    partner_name=partner_name,
                    matching_key=row_key,
                    matched_odoo_id=matched_id,
                    matched_odoo_name=matched_name,
                    selected_company_id=company_id,
                    reason=f"Eligible for UPDATE with warning(s): {'; '.join(row_warnings)}",
                    warnings=row_warnings,
                    fields_to_apply=values,
                )
            )
        else:
            update_count += 1
            items.append(
                PartnerDryRunItem(
                    row_number=row.row_number,
                    action="UPDATE",
                    partner_name=partner_name,
                    matching_key=row_key,
                    matched_odoo_id=matched_id,
                    matched_odoo_name=matched_name,
                    selected_company_id=company_id,
                    reason=f"Existing contact matched via {match_source}; non-empty fields will be updated (blank cells preserved).",
                    fields_to_apply=values,
                )
            )

    return PartnerDryRunSummary(
        selected_company_id=company_id,
        total_rows=len(rows),
        create_count=create_count,
        update_count=update_count,
        skip_count=skip_count,
        warning_count=warning_count,
        error_count=error_count,
        items=items,
    )
