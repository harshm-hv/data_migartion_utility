"""Actual Product Master Data import execution engine with safe batching."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.app.importer.odoo_validator import (
    _ReferenceLookup,
    _build_field_to_col,
    _extract_company_id,
    _extract_skus,
    _prepare_row_values,
)
from backend.app.importer.parser import ParsedRow
from backend.app.importer.validator import validate_rows
from backend.app.odoo.client import OdooAPIError, OdooClient, OdooConnectionError

logger = logging.getLogger(__name__)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Any) -> str:
    """Protect exported CSV cells against spreadsheet formula injection."""
    if value is None:
        return ""
    text = str(value)
    stripped = text.lstrip(" ")
    if stripped and stripped[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text


@dataclass
class ImportRowFailure:
    """Details of a single row that failed during actual import execution."""

    row_number: int
    sku: str | None
    product_name: str | None
    field: str
    message: str
    raw_row_json: str | None = None


@dataclass
class ImportExecutionResult:
    """Aggregated counts, status, skipped rows, warnings, and failures for an import run."""

    total_rows: int
    created_count: int
    updated_count: int
    skipped_count: int
    failed_count: int
    warning_count: int
    status: str
    skipped_rows: list[ImportRowFailure] = field(default_factory=list)
    failures: list[ImportRowFailure] = field(default_factory=list)
    warnings: list[ImportRowFailure] = field(default_factory=list)


def execute_import(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
    company_id: int,
    odoo_client: OdooClient,
    *,
    batch_size: int = 20,
    uom_mapping_data: dict[str, Any] | None = None,
    category_mapping_data: dict[str, Any] | None = None,
    on_batch_progress: Callable[[int, int, int, int], None] | None = None,
) -> ImportExecutionResult:
    """Execute batched product creation/updates against Odoo 19 via JSON-2 API."""
    # 1. Recheck company access before writing anything
    accessible_companies = odoo_client.get_companies()
    accessible_ids = {int(c["id"]) for c in accessible_companies}
    if company_id not in accessible_ids:
        raise OdooAPIError(
            f"Selected company ID {company_id} is not accessible to the configured Odoo user.",
            status_code=403,
        )

    # 2. Run local validation and fetch Odoo reference data
    local_result = validate_rows(rows, mapping)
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

    categories = odoo_client.get_categories(company_id=company_id)
    uoms = odoo_client.get_uoms()

    # Create any confirmed custom UOMs that were not yet created in Odoo 19
    failed_uom_errors: dict[str, str] = {}
    if uom_mapping_data and uom_mapping_data.get("confirmed"):
        existing_uom_by_name = {
            str(u.get("name") or "").strip().lower(): int(u["id"]) for u in uoms
        }
        existing_uom_ids = {int(u["id"]) for u in uoms}
        created_any_uom = False
        for entry in uom_mapping_data.get("mappings") or []:
            if entry.get("action") != "create_new" or entry.get("target_uom_id") is not None:
                continue
            excel_val = str(entry.get("excel_value") or "").strip()
            new_name = str(entry.get("new_uom_name") or excel_val).strip()
            if not new_name:
                continue
            if new_name.lower() in existing_uom_by_name:
                entry["target_uom_id"] = existing_uom_by_name[new_name.lower()]
                entry["target_uom_name"] = new_name
                continue
            rel_id = entry.get("relative_uom_id")
            if rel_id is not None and int(rel_id) not in existing_uom_ids:
                failed_uom_errors[excel_val] = (
                    f"UOM creation blocked for '{new_name}': Reference UOM ID {rel_id} "
                    "no longer exists in Odoo."
                )
                continue
            try:
                new_uom_id = odoo_client.create_uom(
                    name=new_name,
                    relative_uom_id=int(rel_id) if rel_id is not None else None,
                    relative_factor=float(entry.get("relative_factor") or 1.0),
                )
            except (OdooConnectionError, OdooAPIError) as exc:
                failed_uom_errors[excel_val] = (
                    f"Failed to create UOM '{new_name}' in Odoo: {exc}"
                )
                continue
            entry["target_uom_id"] = new_uom_id
            entry["target_uom_name"] = new_name
            existing_uom_by_name[new_name.lower()] = new_uom_id
            existing_uom_ids.add(new_uom_id)
            created_any_uom = True
        if created_any_uom:
            uoms = odoo_client.get_uoms()

    lookup = _ReferenceLookup(
        categories=categories,
        uoms=uoms,
        uom_mapping_data=uom_mapping_data,
        category_mapping_data=category_mapping_data,
    )

    field_to_col = _build_field_to_col(mapping)
    name_col = field_to_col.get("name")
    sku_col = field_to_col.get("default_code")
    uom_col = field_to_col.get("uom_id")

    created_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = 0
    warning_count = 0
    skipped_rows: list[ImportRowFailure] = []
    failures: list[ImportRowFailure] = []
    warnings: list[ImportRowFailure] = []
    processed_skus_in_run: set[str] = set()

    def record_skip(
        row: ParsedRow,
        sku_val: str | None,
        prod_name: str | None,
        field_name: str,
        message: str,
    ) -> None:
        nonlocal skipped_count
        skipped_count += 1
        skipped_rows.append(
            ImportRowFailure(
                row_number=row.row_number,
                sku=sku_val,
                product_name=prod_name,
                field=field_name,
                message=message,
                raw_row_json=json.dumps(row.data, default=str),
            )
        )

    def record_failure(
        row: ParsedRow,
        sku_val: str | None,
        prod_name: str | None,
        field_name: str,
        message: str,
    ) -> None:
        nonlocal failed_count
        failed_count += 1
        failures.append(
            ImportRowFailure(
                row_number=row.row_number,
                sku=sku_val,
                product_name=prod_name,
                field=field_name,
                message=message,
                raw_row_json=json.dumps(row.data, default=str),
            )
        )

    def record_warnings(
        row: ParsedRow,
        sku_val: str | None,
        prod_name: str | None,
    ) -> None:
        nonlocal warning_count
        row_warns = local_warnings_by_row.get(row.row_number, [])
        if row_warns:
            warning_count += len(row_warns)
            for w_field, w_msg in row_warns:
                warnings.append(
                    ImportRowFailure(
                        row_number=row.row_number,
                        sku=sku_val,
                        product_name=prod_name,
                        field=w_field,
                        message=w_msg,
                    )
                )

    # 3. Process rows in manageable batches, rechecking Odoo SKUs per batch
    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        batch_skus = _extract_skus(batch, sku_col)
        existing_products = odoo_client.get_products_by_skus(batch_skus)

        products_by_sku: dict[str, list[dict[str, Any]]] = {}
        for prod in existing_products:
            code = str(prod.get("default_code") or "").strip()
            if code:
                products_by_sku.setdefault(code, []).append(prod)

        for row in batch:
            raw_name = row.data.get(name_col) if name_col else None
            product_name = str(raw_name).strip() if raw_name is not None else None
            if product_name == "":
                product_name = None

            raw_sku = row.data.get(sku_col) if sku_col else None
            sku_str = str(raw_sku).strip() if raw_sku is not None else None
            if sku_str == "":
                sku_str = None

            raw_uom = row.data.get(uom_col) if uom_col else None
            uom_str = str(raw_uom).strip() if raw_uom is not None else None
            if uom_str and uom_str in failed_uom_errors:
                record_skip(row, sku_str, product_name, "uom_id", failed_uom_errors[uom_str])
                continue

            row_local_errors = local_errors_by_row.get(row.row_number, [])
            values, ref_errors = _prepare_row_values(row, field_to_col, lookup)
            all_row_errors = list(row_local_errors) + list(ref_errors)

            if all_row_errors:
                first_field, _ = all_row_errors[0]
                combined_msg = "; ".join(msg for _, msg in all_row_errors)
                record_skip(row, sku_str, product_name, first_field, combined_msg)
                continue

            if not sku_str:
                record_skip(
                    row,
                    None,
                    product_name,
                    "default_code",
                    "Missing required SKU ('default_code').",
                )
                continue

            if sku_str in processed_skus_in_run:
                record_skip(
                    row,
                    sku_str,
                    product_name,
                    "default_code",
                    f"Duplicate SKU '{sku_str}' already processed in this import run.",
                )
                continue
            processed_skus_in_run.add(sku_str)

            matched_list = products_by_sku.get(sku_str, [])

            # Case A: New product -> CREATE in selected company
            if not matched_list:
                create_vals = {**values, "company_id": company_id}
                try:
                    odoo_client.create_product(create_vals, company_id=company_id)
                    created_count += 1
                    record_warnings(row, sku_str, product_name)
                except OdooConnectionError as exc:
                    # Never blindly retry CREATE after an uncertain network/timeout outcome
                    logger.error(
                        "Uncertain CREATE outcome for SKU %s at row %d: %s",
                        sku_str,
                        row.row_number,
                        exc,
                    )
                    record_failure(
                        row,
                        sku_str,
                        product_name,
                        "odoo_create",
                        f"Uncertain CREATE outcome due to network/timeout error (not retried to avoid duplicates): {exc}",
                    )
                except OdooAPIError as exc:
                    record_failure(
                        row,
                        sku_str,
                        product_name,
                        "odoo_create",
                        str(exc),
                    )
                continue

            # Case B: Ambiguous multiple Odoo matches -> SKIP
            if len(matched_list) > 1:
                record_skip(
                    row,
                    sku_str,
                    product_name,
                    "default_code",
                    f"Ambiguous SKU '{sku_str}' matches {len(matched_list)} Odoo products.",
                )
                continue

            matched = matched_list[0]
            matched_id = int(matched["id"])
            prod_company_id = _extract_company_id(matched)

            # Case C: Shared product (company_id=False) -> SKIP (never update)
            if prod_company_id is None:
                record_skip(
                    row,
                    sku_str,
                    product_name,
                    "company_id",
                    f"Shared product (company_id=False) matched for SKU '{sku_str}'; update blocked.",
                )
                continue

            # Case D: Product belonging to another company -> SKIP (never update)
            if prod_company_id != company_id:
                record_skip(
                    row,
                    sku_str,
                    product_name,
                    "company_id",
                    f"Product belongs to another company (ID {prod_company_id}); update blocked.",
                )
                continue

            # Case E: Multi-variant product template -> SKIP
            if int(matched.get("product_variant_count") or 1) > 1:
                record_skip(
                    row,
                    sku_str,
                    product_name,
                    "product_variant_count",
                    "Multi-variant product template; flagged for manual review.",
                )
                continue

            # Case F: Existing product in selected company -> UPDATE non-empty fields
            if not values:
                record_skip(
                    row,
                    sku_str,
                    product_name,
                    "fields",
                    "No non-empty mapped fields to update.",
                )
                continue

            try:
                odoo_client.write_product(matched_id, values, company_id=company_id)
                updated_count += 1
                record_warnings(row, sku_str, product_name)
            except (OdooConnectionError, OdooAPIError) as exc:
                record_failure(
                    row,
                    sku_str,
                    product_name,
                    "odoo_update",
                    str(exc),
                )

        if on_batch_progress is not None:
            on_batch_progress(created_count, updated_count, skipped_count, failed_count)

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
