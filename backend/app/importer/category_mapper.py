"""Dynamic Odoo 19 `product.category` detection, matching, and confirmation."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from backend.app.importer.parser import ParsedRow
from backend.app.schemas.imports import CategoryMappingConfirmItem, CategoryMappingEntry


class CategoryMappingValidationError(ValueError):
    """Raised when submitted product category mappings are invalid."""


def normalize_category_path(value: str) -> str:
    """Normalize whitespace around '/' in category paths for case-insensitive matching."""
    cleaned = re.sub(r"\s*/\s*", " / ", value.strip())
    return re.sub(r"\s+", " ", cleaned).lower()


def strip_generic_all_prefix(norm_path: str) -> str | None:
    """Strip a leading generic 'all / ' root prefix if present."""
    prefix = "all / "
    if norm_path.startswith(prefix):
        stripped = norm_path[len(prefix) :].strip()
        return stripped or None
    return None


def match_odoo_category(
    raw_value: str,
    by_complete_path: dict[str, list[dict[str, Any]]],
    by_leaf_name: dict[str, list[dict[str, Any]]],
) -> tuple[dict[str, Any] | None, str]:
    """Match an Excel category value against Odoo `complete_name` and `name` unambiguously."""
    norm_path = normalize_category_path(raw_value)
    stripped_path = strip_generic_all_prefix(norm_path)

    # 1. Exact full-path match (with or without leading 'All / ')
    for candidate_path in (norm_path, stripped_path):
        if not candidate_path:
            continue
        path_matches = by_complete_path.get(candidate_path, [])
        if len(path_matches) == 1:
            matched = path_matches[0]
            return matched, f"Exact path match with Odoo category '{matched['complete_name']}'."
        if len(path_matches) > 1:
            return None, (
                f"Ambiguous category path '{raw_value}' matches "
                f"{len(path_matches)} Odoo categories."
            )

    # 2. Unambiguous leaf/root name match (exact value or after stripping 'All / ')
    leaf_candidates = [norm_path]
    if stripped_path and "/" not in stripped_path:
        leaf_candidates.append(stripped_path)

    for candidate_leaf in leaf_candidates:
        leaf_matches = by_leaf_name.get(candidate_leaf, [])
        if len(leaf_matches) == 1:
            matched = leaf_matches[0]
            return matched, f"Exact name match with Odoo category '{matched['complete_name']}'."
        if len(leaf_matches) > 1:
            return None, (
                f"Ambiguous category name '{raw_value}' matches "
                f"{len(leaf_matches)} Odoo categories."
            )

    return None, (
        f"Product category '{raw_value}' was not found in Odoo; "
        "please select an existing Odoo category."
    )


def normalize_odoo_categories(raw_categories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize raw `product.category` records from Odoo 19."""
    normalized: list[dict[str, Any]] = []
    for cat in raw_categories:
        parent = cat.get("parent_id")
        parent_id: int | None = None
        parent_name: str | None = None
        if isinstance(parent, (list, tuple)) and len(parent) >= 2:
            parent_id = int(parent[0])
            parent_name = str(parent[1])
        elif isinstance(parent, int):
            parent_id = parent
        name = str(cat.get("name") or "")
        complete_name = str(cat.get("complete_name") or name)
        normalized.append(
            {
                "id": int(cat["id"]),
                "name": name,
                "complete_name": complete_name,
                "parent_id": parent_id,
                "parent_name": parent_name,
            }
        )
    return normalized


def detect_excel_category_counts(rows: list[ParsedRow], category_col: str | None) -> dict[str, int]:
    """Return distinct non-empty Excel category values mapped to their row counts."""
    if not category_col:
        return {}
    counts: Counter[str] = Counter()
    for row in rows:
        raw = row.data.get(category_col)
        if raw is None:
            continue
        val = str(raw).strip()
        if val:
            counts[val] += 1
    return dict(counts)


def build_category_suggestions(
    rows: list[ParsedRow],
    category_col: str | None,
    raw_odoo_categories: list[dict[str, Any]],
    saved_entries: list[dict[str, Any]] | None = None,
) -> list[CategoryMappingEntry]:
    """Match Excel category values against live Odoo `product.category` names and paths."""
    counts = detect_excel_category_counts(rows, category_col)
    if not counts:
        return []

    categories = normalize_odoo_categories(raw_odoo_categories)
    by_complete_path: dict[str, list[dict[str, Any]]] = {}
    by_leaf_name: dict[str, list[dict[str, Any]]] = {}

    for cat in categories:
        comp_key = normalize_category_path(cat["complete_name"])
        leaf_key = cat["name"].strip().lower()
        if comp_key:
            by_complete_path.setdefault(comp_key, []).append(cat)
        if leaf_key:
            by_leaf_name.setdefault(leaf_key, []).append(cat)

    saved_by_val = {str(item["excel_value"]): item for item in (saved_entries or [])}
    entries: list[CategoryMappingEntry] = []

    for excel_val, row_count in counts.items():
        if excel_val in saved_by_val:
            saved = dict(saved_by_val[excel_val])
            saved["row_count"] = row_count
            entries.append(CategoryMappingEntry(**saved))
            continue

        matched, reason = match_odoo_category(excel_val, by_complete_path, by_leaf_name)

        if matched is not None:
            entries.append(
                CategoryMappingEntry(
                    excel_value=excel_val,
                    row_count=row_count,
                    action="use_existing",
                    target_category_id=matched["id"],
                    target_category_name=matched["name"],
                    target_complete_name=matched["complete_name"],
                    status="suggested",
                    suggestion_reason=reason,
                )
            )
        else:
            entries.append(
                CategoryMappingEntry(
                    excel_value=excel_val,
                    row_count=row_count,
                    action="use_existing",
                    status="needs_configuration",
                    suggestion_reason=reason,
                )
            )

    return entries


def validate_category_mappings(
    detected_counts: dict[str, int],
    submitted_items: list[CategoryMappingConfirmItem],
    raw_odoo_categories: list[dict[str, Any]],
    *,
    confirm: bool,
) -> list[CategoryMappingEntry]:
    """Validate admin-selected Odoo categories without creating or modifying categories."""
    categories = normalize_odoo_categories(raw_odoo_categories)
    by_id = {cat["id"]: cat for cat in categories}

    submitted_by_val: dict[str, CategoryMappingConfirmItem] = {}
    for item in submitted_items:
        key = item.excel_value.strip()
        if key in submitted_by_val:
            raise CategoryMappingValidationError(f"Duplicate category mapping entry for '{key}'.")
        submitted_by_val[key] = item

    missing = [v for v in detected_counts if v not in submitted_by_val]
    if missing:
        raise CategoryMappingValidationError(
            f"Missing category mapping configuration for: {', '.join(missing)}."
        )
    unknown = [v for v in submitted_by_val if v not in detected_counts]
    if unknown:
        raise CategoryMappingValidationError(
            f"Unknown Excel category value(s) not present in spreadsheet: {', '.join(unknown)}."
        )

    validated: list[CategoryMappingEntry] = []
    for excel_val, row_count in detected_counts.items():
        item = submitted_by_val[excel_val]
        if item.action == "reject":
            validated.append(
                CategoryMappingEntry(
                    excel_value=excel_val,
                    row_count=row_count,
                    action="reject",
                    status="rejected",
                    suggestion_reason="Rejected by administrator.",
                )
            )
            continue

        if item.target_category_id is None or item.target_category_id not in by_id:
            raise CategoryMappingValidationError(
                f"Selected Odoo category ID {item.target_category_id!r} for '{excel_val}' does not exist."
            )
        target = by_id[item.target_category_id]
        validated.append(
            CategoryMappingEntry(
                excel_value=excel_val,
                row_count=row_count,
                action="use_existing",
                target_category_id=target["id"],
                target_category_name=target["name"],
                target_complete_name=target["complete_name"],
                status="confirmed" if confirm else "suggested",
            )
        )

    return validated
