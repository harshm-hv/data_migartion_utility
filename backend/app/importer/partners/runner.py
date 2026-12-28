"""Two-pass batched import execution engine for Odoo 19 `res.partner`."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from app.importer.parser import ParsedRow
from app.importer.partners.odoo_validator import (
    _PartnerReferenceLookup,
    _build_field_to_col,
    _clean_str,
    _extract_company_id,
    _fetch_existing_partners_by_keys,
    _match_partner_by_priority,
    _prepare_partner_values,
)
from app.importer.partners.validator import validate_partner_rows
from app.importer.runner import ImportExecutionResult, ImportRowFailure
from app.odoo.client import OdooAPIError, OdooClient, OdooConnectionError

logger = logging.getLogger(__name__)


def _is_company_row(row: ParsedRow, ct_col: str | None) -> bool:
    if not ct_col:
        return False
    val = _clean_str(row.data.get(ct_col))
    return val is not None and val.lower() == "company"


def execute_partner_import(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
    company_id: int,
    odoo_client: OdooClient,
    *,
    batch_size: int = 20,
    default_role: str | None = None,
    on_batch_progress: Callable[[int, int, int, int], None] | None = None,
) -> ImportExecutionResult:
    """Execute two-pass batched `res.partner` creation/updates against Odoo 19."""
    # 1. Recheck company access before writing anything
    accessible_companies = odoo_client.get_companies()
    accessible_ids = {int(c["id"]) for c in accessible_companies}
    if company_id not in accessible_ids:
        raise OdooAPIError(
            f"Selected company ID {company_id} is not accessible to the configured Odoo user.",
            status_code=403,
        )

    # 2. Local validation & Odoo reference preloads
    local_result = validate_partner_rows(rows, mapping)
    local_errors_by_row: dict[int, list[tuple[str, str]]] = {}
    local_warnings_by_row: dict[int, list[tuple[str, str]]] = {}
    for issue in local_result.issues:
        if issue.severity == "error":
            local_errors_by_row.setdefault(issue.row_number, []).append(
                (issue.field, issue.message)
            )
        else:
            local_warnings_by_row.setdefault(issue.row_number, []).append(
                (issue.field, issue.message)
            )

    field_to_col = _build_field_to_col(mapping)
    name_col = field_to_col.get("name")
    ct_col = field_to_col.get("company_type")
    vat_col = field_to_col.get("vat")
    ref_col = field_to_col.get("ref")
    email_col = field_to_col.get("email")
    parent_col = field_to_col.get("parent_id")

    countries = odoo_client.get_countries()
    states = odoo_client.get_states()
    tags = odoo_client.get_partner_categories()
    rank_status = odoo_client.get_partner_rank_field_status()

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

    # Partition into Pass 1 (companies) and Pass 2 (individual/child contacts)
    company_rows = [r for r in rows if _is_company_row(r, ct_col)]
    contact_rows = [r for r in rows if not _is_company_row(r, ct_col)]

    valid_pass1_names: set[str] = set()
    for r in company_rows:
        if r.row_number not in local_errors_by_row and name_col:
            if n := _clean_str(r.data.get(name_col)):
                valid_pass1_names.add(n.lower())

    lookup = _PartnerReferenceLookup(
        countries=countries,
        states=states,
        tags=tags,
        odoo_companies=odoo_companies,
        pending_file_companies=valid_pass1_names,
    )

    created_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = 0
    warning_count = 0
    skipped_rows: list[ImportRowFailure] = []
    failures: list[ImportRowFailure] = []
    warnings: list[ImportRowFailure] = []

    processed_vats: set[str] = set()
    processed_refs: set[str] = set()
    processed_emails: set[str] = set()
    pass1_company_ids_by_name: dict[str, int] = {}

    def record_skip(
        row: ParsedRow,
        key_val: str | None,
        partner_name: str | None,
        field_name: str,
        message: str,
    ) -> None:
        nonlocal skipped_count
        skipped_count += 1
        skipped_rows.append(
            ImportRowFailure(
                row_number=row.row_number,
                sku=key_val,
                product_name=partner_name,
                field=field_name,
                message=message,
                raw_row_json=json.dumps(row.data, default=str),
            )
        )

    def record_failure(
        row: ParsedRow,
        key_val: str | None,
        partner_name: str | None,
        field_name: str,
        message: str,
    ) -> None:
        nonlocal failed_count
        failed_count += 1
        failures.append(
            ImportRowFailure(
                row_number=row.row_number,
                sku=key_val,
                product_name=partner_name,
                field=field_name,
                message=message,
                raw_row_json=json.dumps(row.data, default=str),
            )
        )

    def record_warnings(
        row: ParsedRow,
        key_val: str | None,
        partner_name: str | None,
        extra_warnings: list[tuple[str, str]],
    ) -> None:
        nonlocal warning_count
        all_w = list(local_warnings_by_row.get(row.row_number, [])) + list(extra_warnings)
        if all_w:
            warning_count += len(all_w)
            for w_field, w_msg in all_w:
                warnings.append(
                    ImportRowFailure(
                        row_number=row.row_number,
                        sku=key_val,
                        product_name=partner_name,
                        field=w_field,
                        message=w_msg,
                    )
                )

    def _process_pass(pass_rows: list[ParsedRow], is_pass1: bool) -> None:
        nonlocal created_count, updated_count
        for start in range(0, len(pass_rows), batch_size):
            batch = pass_rows[start : start + batch_size]
            by_vat, by_ref, by_email = _fetch_existing_partners_by_keys(
                batch, field_to_col, odoo_client
            )

            for row in batch:
                partner_name = _clean_str(row.data.get(name_col)) if name_col else None
                vat_val = _clean_str(row.data.get(vat_col)) if vat_col else None
                ref_val = _clean_str(row.data.get(ref_col)) if ref_col else None
                email_val = _clean_str(row.data.get(email_col)) if email_col else None
                row_key = vat_val or ref_val or email_val

                row_local_errors = local_errors_by_row.get(row.row_number, [])
                values, ref_errors, ref_warnings = _prepare_partner_values(
                    row, field_to_col, lookup, rank_status, default_role
                )
                all_row_errors = list(row_local_errors) + list(ref_errors)

                if all_row_errors:
                    first_field, _ = all_row_errors[0]
                    combined_msg = "; ".join(msg for _, msg in all_row_errors)
                    record_skip(row, row_key, partner_name, first_field, combined_msg)
                    continue

                # Resolve pending Pass 1 parent_id in Pass 2
                pending_parent = values.get("parent_id")
                if isinstance(pending_parent, str) and pending_parent.startswith("pending:"):
                    parent_name_raw = pending_parent[len("pending:") :]
                    resolved_pid = pass1_company_ids_by_name.get(parent_name_raw.lower())
                    if resolved_pid is None:
                        record_skip(
                            row,
                            row_key,
                            partner_name,
                            "parent_id",
                            f"Parent company '{parent_name_raw}' was not created or updated in Pass 1.",
                        )
                        continue
                    values["parent_id"] = resolved_pid

                # Prevent intra-run duplicate creation/updates on matching keys
                dup_msg: str | None = None
                if vat_val and vat_val.upper() in processed_vats:
                    dup_msg = f"Duplicate VAT '{vat_val}' already processed in this run."
                elif ref_val and ref_val in processed_refs:
                    dup_msg = f"Duplicate Ref '{ref_val}' already processed in this run."
                elif email_val and email_val.lower() in processed_emails:
                    dup_msg = f"Duplicate Email '{email_val}' already processed in this run."
                if dup_msg:
                    record_skip(row, row_key, partner_name, "matching_key", dup_msg)
                    continue

                if vat_val:
                    processed_vats.add(vat_val.upper())
                if ref_val:
                    processed_refs.add(ref_val)
                if email_val:
                    processed_emails.add(email_val.lower())

                matched_list, match_source = _match_partner_by_priority(
                    vat_val, ref_val, email_val, by_vat, by_ref, by_email
                )

                if not matched_list:
                    create_vals = {**values, "company_id": company_id}
                    try:
                        new_id = odoo_client.create_partner(create_vals, company_id=company_id)
                        created_count += 1
                        if is_pass1 and partner_name:
                            pass1_company_ids_by_name[partner_name.lower()] = new_id
                        record_warnings(row, row_key, partner_name, ref_warnings)
                    except OdooConnectionError as exc:
                        logger.error(
                            "Uncertain CREATE outcome for partner row %d (%s): %s",
                            row.row_number,
                            row_key,
                            exc,
                        )
                        record_failure(
                            row,
                            row_key,
                            partner_name,
                            "odoo_create",
                            f"Uncertain CREATE outcome due to network/timeout error (not retried): {exc}",
                        )
                    except OdooAPIError as exc:
                        record_failure(row, row_key, partner_name, "odoo_create", str(exc))
                    continue

                if len(matched_list) > 1:
                    record_skip(
                        row,
                        row_key,
                        partner_name,
                        "matching_key",
                        f"Ambiguous match on {match_source} ({len(matched_list)} Odoo contacts).",
                    )
                    continue

                matched = matched_list[0]
                matched_id = int(matched["id"])
                prod_company_id = _extract_company_id(matched)

                if prod_company_id is None:
                    record_skip(
                        row,
                        row_key,
                        partner_name,
                        "company_id",
                        f"Shared contact (company_id=False) matched via {match_source}; update blocked.",
                    )
                    continue

                if prod_company_id != company_id:
                    record_skip(
                        row,
                        row_key,
                        partner_name,
                        "company_id",
                        f"Contact belongs to another company (ID {prod_company_id}); update blocked.",
                    )
                    continue

                if not values:
                    record_skip(
                        row,
                        row_key,
                        partner_name,
                        "fields",
                        "No non-empty mapped fields to update.",
                    )
                    continue

                try:
                    odoo_client.write_partner(matched_id, values, company_id=company_id)
                    updated_count += 1
                    if is_pass1 and partner_name:
                        pass1_company_ids_by_name[partner_name.lower()] = matched_id
                    record_warnings(row, row_key, partner_name, ref_warnings)
                except (OdooConnectionError, OdooAPIError) as exc:
                    record_failure(row, row_key, partner_name, "odoo_update", str(exc))

            if on_batch_progress is not None:
                on_batch_progress(created_count, updated_count, skipped_count, failed_count)

    # Pass 1: Companies first; Pass 2: Individual/child contacts
    if company_rows:
        _process_pass(company_rows, is_pass1=True)
    if contact_rows:
        _process_pass(contact_rows, is_pass1=False)

    if failed_count == 0 and skipped_count == 0:
        final_status = "completed"
    elif (created_count + updated_count) > 0:
        final_status = "partially_completed"
    else:
        final_status = "failed"

    return ImportExecutionResult(
        total_rows=len(rows),
        created_count=created_count,
        updated_count=updated_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        warning_count=warning_count,
        status=final_status,
        skipped_rows=skipped_rows,
        failures=failures,
        warnings=warnings,
    )
