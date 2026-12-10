"""Odoo 19 reference resolution, company-safety validation, and dry-run engine."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from backend.app.importer.category_mapper import (
    match_odoo_category,
    normalize_category_path,
)
from backend.app.importer.parser import ParsedRow
from backend.app.importer.validator import ValidationIssue, ValidationResult, validate_rows
from backend.app.odoo.client import OdooClient

UOM_VALUE_ALIASES: dict[str, str] = {
    "pcs": "Units",
    "hr": "Hours",
}

PRODUCT_TYPE_MAP: dict[str, tuple[str, bool]] = {
    "storable product": ("consu", True),
    "stockable": ("consu", True),
    "storable": ("consu", True),
    "product": ("consu", True),
    "consumable": ("consu", False),
    "consu": ("consu", False),
    "goods": ("consu", False),
    "service": ("service", False),
}


@dataclass
class DryRunItem:
    """Classification of a single spreadsheet row during dry run."""

    row_number: int
    action: Literal["CREATE", "UPDATE", "SKIP", "WARNING"]
    product_name: str | None
    sku: str | None
    matched_odoo_id: int | None
    matched_odoo_name: str | None
    selected_company_id: int
    reason: str
    warnings: list[str] = field(default_factory=list)
    fields_to_apply: dict[str, Any] = field(default_factory=dict)


@dataclass
class DryRunSummary:
    """Aggregated dry-run counts and row-level results."""

    selected_company_id: int
    total_rows: int
    create_count: int
    update_count: int
    skip_count: int
    warning_count: int
    error_count: int
    items: list[DryRunItem] = field(default_factory=list)


class _ReferenceLookup:
    """Case-insensitive Odoo `product.category` and `uom.uom` resolver."""

    def __init__(
        self,
        categories: list[dict[str, Any]],
        uoms: list[dict[str, Any]],
        uom_mapping_data: dict[str, Any] | None = None,
        category_mapping_data: dict[str, Any] | None = None,
    ) -> None:
        self._cat_by_id: dict[int, dict[str, Any]] = {}
        self._cat_by_complete: dict[str, list[dict[str, Any]]] = {}
        self._cat_by_name: dict[str, list[dict[str, Any]]] = {}
        for cat in categories:
            cat_id = int(cat["id"])
            cat_entry = {
                "id": cat_id,
                "name": str(cat.get("name") or ""),
                "complete_name": str(cat.get("complete_name") or cat.get("name") or ""),
            }
            self._cat_by_id[cat_id] = cat_entry
            comp = normalize_category_path(cat_entry["complete_name"])
            name = cat_entry["name"].strip().lower()
            if comp:
                self._cat_by_complete.setdefault(comp, []).append(cat_entry)
            if name:
                self._cat_by_name.setdefault(name, []).append(cat_entry)

        self._confirmed_category_map: dict[str, dict[str, Any]] = {}
        if category_mapping_data and category_mapping_data.get("confirmed"):
            for entry in category_mapping_data.get("mappings") or []:
                key = str(entry.get("excel_value") or "").strip()
                if key:
                    self._confirmed_category_map[key] = entry

        self._uom_by_id: dict[int, dict[str, Any]] = {}
        self._uom_by_name: dict[str, list[int]] = {}
        for uom in uoms:
            uom_id = int(uom["id"])
            self._uom_by_id[uom_id] = uom
            name = str(uom.get("name") or "").strip().lower()
            if name:
                self._uom_by_name.setdefault(name, []).append(uom_id)

        self._confirmed_uom_map: dict[str, dict[str, Any]] = {}
        if uom_mapping_data and uom_mapping_data.get("confirmed"):
            for entry in uom_mapping_data.get("mappings") or []:
                key = str(entry.get("excel_value") or "").strip()
                if key:
                    self._confirmed_uom_map[key] = entry

    def resolve_category(self, raw_value: Any) -> tuple[int | None, str | None]:
        """Resolve a spreadsheet category value to an Odoo `product.category` ID."""
        if raw_value is None or str(raw_value).strip() == "":
            return None, None
        raw_str = str(raw_value).strip()

        if raw_str in self._confirmed_category_map:
            entry = self._confirmed_category_map[raw_str]
            if entry.get("action") == "reject":
                return None, f"Product category '{raw_str}' was rejected by administrator."
            target_id = entry.get("target_category_id")
            if target_id is None or int(target_id) not in self._cat_by_id:
                return None, f"Configured Odoo category ID {target_id!r} for '{raw_str}' no longer exists in Odoo."
            return int(target_id), None

        matched, err_reason = match_odoo_category(
            raw_str, self._cat_by_complete, self._cat_by_name
        )
        if matched is not None:
            return int(matched["id"]), None
        return None, err_reason

    def resolve_uom(self, raw_value: Any) -> tuple[int | str | None, str | None]:
        """Resolve a spreadsheet UOM value to an Odoo `uom.uom` ID (or pending new UOM)."""
        if raw_value is None or str(raw_value).strip() == "":
            return None, None
        raw_str = str(raw_value).strip()

        if raw_str in self._confirmed_uom_map:
            entry = self._confirmed_uom_map[raw_str]
            action = entry.get("action")
            if action == "reject":
                return None, f"Unit of Measure '{raw_str}' was rejected by administrator."
            target_id = entry.get("target_uom_id")
            if target_id is not None:
                if int(target_id) not in self._uom_by_id:
                    return None, f"Configured Odoo UOM ID {target_id} for '{raw_str}' no longer exists in Odoo."
                return int(target_id), None
            if action == "create_new":
                rel_id = entry.get("relative_uom_id")
                if rel_id is not None and int(rel_id) not in self._uom_by_id:
                    return None, f"Reference UOM ID {rel_id} for new UOM '{entry.get('new_uom_name')}' no longer exists in Odoo."
                new_name = str(entry.get("new_uom_name") or raw_str).strip()
                existing_ids = self._uom_by_name.get(new_name.lower()) or []
                if len(existing_ids) == 1:
                    return existing_ids[0], None
                return f"pending:{new_name}", None

        target = UOM_VALUE_ALIASES.get(raw_str.lower(), raw_str).lower()

        matches = self._uom_by_name.get(target) or []
        if not matches and target != raw_str.lower():
            matches = self._uom_by_name.get(raw_str.lower()) or []

        if len(matches) == 1:
            return matches[0], None
        if len(matches) > 1:
            return None, f"Ambiguous Unit of Measure '{raw_str}' matches {len(matches)} Odoo UOMs."
        return None, f"Unit of Measure '{raw_str}' was not found in Odoo."


def _extract_company_id(odoo_product: dict[str, Any]) -> int | None:
    """Return the integer company_id from an Odoo record, or None if shared (False)."""
    raw = odoo_product.get("company_id")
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


def _extract_skus(rows: list[ParsedRow], sku_col: str | None) -> list[str]:
    if not sku_col:
        return []
    skus: list[str] = []
    seen: set[str] = set()
    for row in rows:
        raw = row.data.get(sku_col)
        if raw is None:
            continue
        sku = str(raw).strip()
        if sku and sku not in seen:
            seen.add(sku)
            skus.append(sku)
    return skus


def _prepare_row_values(
    row: ParsedRow,
    field_to_col: dict[str, str],
    lookup: _ReferenceLookup,
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """Build Odoo 19 `product.template` field values (omitting blank cells) and errors."""
    values: dict[str, Any] = {}
    errors: list[tuple[str, str]] = []

    for odoo_field, source_col in field_to_col.items():
        raw_val = row.data.get(source_col)
        if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
            continue  # Preserve existing Odoo values when Excel cell is blank

        if odoo_field == "categ_id":
            cat_id, err = lookup.resolve_category(raw_val)
            if err:
                errors.append(("categ_id", err))
            elif cat_id is not None:
                values["categ_id"] = cat_id
        elif odoo_field == "uom_id":
            uom_id, err = lookup.resolve_uom(raw_val)
            if err:
                errors.append(("uom_id", err))
            elif uom_id is not None:
                values["uom_id"] = uom_id
        elif odoo_field == "type":
            norm_type = str(raw_val).strip().lower()
            mapped = PRODUCT_TYPE_MAP.get(norm_type)
            if mapped is None:
                errors.append(("type", f"Unsupported Product Type '{raw_val}'."))
            else:
                values["type"] = mapped[0]
                values["is_storable"] = mapped[1]
        elif odoo_field in ("list_price", "standard_price", "weight"):
            try:
                values[odoo_field] = float(str(raw_val).replace(",", "").strip())
            except ValueError:
                pass  # Already reported by local validator
        else:
            values[odoo_field] = str(raw_val).strip()

    return values, errors


def validate_with_odoo(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
    company_id: int,
    odoo_client: OdooClient,
    uom_mapping_data: dict[str, Any] | None = None,
    category_mapping_data: dict[str, Any] | None = None,
) -> ValidationResult:
    """Validate spreadsheet rows locally and against live Odoo 19 reference data."""
    local_result = validate_rows(rows, mapping)
    issues: list[ValidationIssue] = list(local_result.issues)

    field_to_col = _build_field_to_col(mapping)
    sku_col = field_to_col.get("default_code")
    skus = _extract_skus(rows, sku_col)

    categories = odoo_client.get_categories(company_id=company_id)
    uoms = odoo_client.get_uoms()
    lookup = _ReferenceLookup(
        categories=categories,
        uoms=uoms,
        uom_mapping_data=uom_mapping_data,
        category_mapping_data=category_mapping_data,
    )

    # Fetch existing products without restricting allowed_company_ids if user has multi-company
    # access so we can detect and explicitly block products belonging to other companies.
    existing_products = odoo_client.get_products_by_skus(skus)
    products_by_sku: dict[str, list[dict[str, Any]]] = {}
    for prod in existing_products:
        code = str(prod.get("default_code") or "").strip()
        if code:
            products_by_sku.setdefault(code, []).append(prod)

    error_rows = {i.row_number for i in issues if i.severity == "error"}
    warning_rows = {i.row_number for i in issues if i.severity == "warning"}

    def add_issue(
        row: ParsedRow,
        field_name: str,
        sku_val: str | None,
        severity: Literal["error", "warning"],
        message: str,
    ) -> None:
        issues.append(
            ValidationIssue(
                row_number=row.row_number,
                field=field_name,
                sku=sku_val,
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
        raw_sku = row.data.get(sku_col) if sku_col else None
        sku_str = str(raw_sku).strip() if raw_sku is not None else None
        if sku_str == "":
            sku_str = None

        _, ref_errors = _prepare_row_values(row, field_to_col, lookup)
        for field_name, msg in ref_errors:
            add_issue(row, field_name, sku_str, "error", msg)

        if sku_str and sku_str in products_by_sku:
            matched_list = products_by_sku[sku_str]
            if len(matched_list) > 1:
                add_issue(
                    row,
                    "default_code",
                    sku_str,
                    "warning",
                    f"Multiple Odoo products ({len(matched_list)}) match SKU '{sku_str}'; flagged for manual review.",
                )
                continue

            matched = matched_list[0]
            prod_company_id = _extract_company_id(matched)
            if prod_company_id is None:
                add_issue(
                    row,
                    "default_code",
                    sku_str,
                    "warning",
                    f"Shared product (company_id=False) matched for SKU '{sku_str}'. Update is blocked.",
                )
            elif prod_company_id != company_id:
                add_issue(
                    row,
                    "default_code",
                    sku_str,
                    "warning",
                    f"SKU '{sku_str}' belongs to another company (ID {prod_company_id}); update is blocked.",
                )
            elif int(matched.get("product_variant_count") or 1) > 1:
                add_issue(
                    row,
                    "default_code",
                    sku_str,
                    "warning",
                    f"Existing product '{matched.get('name')}' has multiple variants; flagged for manual review.",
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


def run_dry_run(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
    company_id: int,
    odoo_client: OdooClient,
    uom_mapping_data: dict[str, Any] | None = None,
    category_mapping_data: dict[str, Any] | None = None,
) -> DryRunSummary:
    """Perform a read-only dry run against Odoo 19 and classify every row."""
    local_result = validate_rows(rows, mapping)
    local_errors_by_row: dict[int, list[str]] = {}
    local_warnings_by_row: dict[int, list[str]] = {}
    for issue in local_result.issues:
        if issue.severity == "error":
            local_errors_by_row.setdefault(issue.row_number, []).append(issue.message)
        else:
            local_warnings_by_row.setdefault(issue.row_number, []).append(issue.message)

    field_to_col = _build_field_to_col(mapping)
    name_col = field_to_col.get("name")
    sku_col = field_to_col.get("default_code")
    skus = _extract_skus(rows, sku_col)

    categories = odoo_client.get_categories(company_id=company_id)
    uoms = odoo_client.get_uoms()
    lookup = _ReferenceLookup(
        categories=categories,
        uoms=uoms,
        uom_mapping_data=uom_mapping_data,
        category_mapping_data=category_mapping_data,
    )

    existing_products = odoo_client.get_products_by_skus(skus)
    products_by_sku: dict[str, list[dict[str, Any]]] = {}
    for prod in existing_products:
        code = str(prod.get("default_code") or "").strip()
        if code:
            products_by_sku.setdefault(code, []).append(prod)

    items: list[DryRunItem] = []
    create_count = 0
    update_count = 0
    skip_count = 0
    warning_count = 0
    error_count = 0

    for row in rows:
        raw_name = row.data.get(name_col) if name_col else None
        product_name = str(raw_name).strip() if raw_name is not None else None
        if product_name == "":
            product_name = None

        raw_sku = row.data.get(sku_col) if sku_col else None
        sku_str = str(raw_sku).strip() if raw_sku is not None else None
        if sku_str == "":
            sku_str = None

        values, ref_errors = _prepare_row_values(row, field_to_col, lookup)
        row_errors = list(local_errors_by_row.get(row.row_number, []))
        row_errors.extend(msg for _, msg in ref_errors)
        row_warnings = list(local_warnings_by_row.get(row.row_number, []))

        if row_errors:
            error_count += 1
            skip_count += 1
            items.append(
                DryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    product_name=product_name,
                    sku=sku_str,
                    matched_odoo_id=None,
                    matched_odoo_name=None,
                    selected_company_id=company_id,
                    reason="; ".join(row_errors),
                    fields_to_apply={},
                )
            )
            continue

        matched_list = products_by_sku.get(sku_str or "", [])
        if not matched_list:
            create_fields = {**values, "company_id": company_id}
            if row_warnings:
                warning_count += 1
                items.append(
                    DryRunItem(
                        row_number=row.row_number,
                        action="WARNING",
                        product_name=product_name,
                        sku=sku_str,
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
                    DryRunItem(
                        row_number=row.row_number,
                        action="CREATE",
                        product_name=product_name,
                        sku=sku_str,
                        matched_odoo_id=None,
                        matched_odoo_name=None,
                        selected_company_id=company_id,
                        reason=f"New product; will be created under company {company_id}.",
                        fields_to_apply=create_fields,
                    )
                )
            continue

        if len(matched_list) > 1:
            skip_count += 1
            items.append(
                DryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    product_name=product_name,
                    sku=sku_str,
                    matched_odoo_id=None,
                    matched_odoo_name=None,
                    selected_company_id=company_id,
                    reason=f"Ambiguous SKU '{sku_str}' matches {len(matched_list)} Odoo products; skipped.",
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
                DryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    product_name=product_name,
                    sku=sku_str,
                    matched_odoo_id=matched_id,
                    matched_odoo_name=matched_name,
                    selected_company_id=company_id,
                    reason="Shared product (company_id=False) cannot be updated.",
                    fields_to_apply={},
                )
            )
        elif prod_company_id != company_id:
            skip_count += 1
            items.append(
                DryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    product_name=product_name,
                    sku=sku_str,
                    matched_odoo_id=matched_id,
                    matched_odoo_name=matched_name,
                    selected_company_id=company_id,
                    reason=f"Product belongs to another company (ID {prod_company_id}); update blocked.",
                    fields_to_apply={},
                )
            )
        elif int(matched.get("product_variant_count") or 1) > 1:
            skip_count += 1
            items.append(
                DryRunItem(
                    row_number=row.row_number,
                    action="SKIP",
                    product_name=product_name,
                    sku=sku_str,
                    matched_odoo_id=matched_id,
                    matched_odoo_name=matched_name,
                    selected_company_id=company_id,
                    reason="Multi-variant product template; flagged for manual review.",
                    fields_to_apply={},
                )
            )
        else:
            if row_warnings:
                warning_count += 1
                items.append(
                    DryRunItem(
                        row_number=row.row_number,
                        action="WARNING",
                        product_name=product_name,
                        sku=sku_str,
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
                    DryRunItem(
                        row_number=row.row_number,
                        action="UPDATE",
                        product_name=product_name,
                        sku=sku_str,
                        matched_odoo_id=matched_id,
                        matched_odoo_name=matched_name,
                        selected_company_id=company_id,
                        reason="Existing product in selected company; non-empty fields will be updated (blank cells preserved).",
                        fields_to_apply=values,
                    )
                )

    return DryRunSummary(
        selected_company_id=company_id,
        total_rows=len(rows),
        create_count=create_count,
        update_count=update_count,
        skip_count=skip_count,
        warning_count=warning_count,
        error_count=error_count,
        items=items,
    )
