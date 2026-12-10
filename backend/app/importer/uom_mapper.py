"""Dynamic UOM detection, suggestion, conversion validation, and Odoo 19 creation."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from backend.app.importer.parser import ParsedRow
from backend.app.odoo.client import OdooClient
from backend.app.schemas.imports import UomMappingConfirmItem, UomMappingEntry

# Safe non-packaging synonyms only; never assume universal ratios for Pack/Box/etc.
SAFE_UOM_SYNONYMS: dict[str, str] = {
    "pcs": "Units",
    "pc": "Units",
    "piece": "Units",
    "pieces": "Units",
    "hr": "Hours",
    "hrs": "Hours",
}


class UomMappingValidationError(ValueError):
    """Raised when submitted UOM mappings or conversions are invalid or incompatible."""


def normalize_odoo_uoms(raw_uoms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize raw `uom.uom` records from Odoo 19 into flat dictionaries."""
    normalized: list[dict[str, Any]] = []
    for uom in raw_uoms:
        rel = uom.get("relative_uom_id")
        rel_id: int | None = None
        rel_name: str | None = None
        if isinstance(rel, (list, tuple)) and len(rel) >= 2:
            rel_id = int(rel[0])
            rel_name = str(rel[1])
        elif isinstance(rel, int):
            rel_id = rel
        normalized.append(
            {
                "id": int(uom["id"]),
                "name": str(uom["name"]),
                "uom_category": None,
                "relative_uom_id": rel_id,
                "relative_uom_name": rel_name,
                "relative_factor": float(uom.get("relative_factor") or 1.0),
            }
        )

    by_id = {u["id"]: u for u in normalized}
    for u in normalized:
        curr = u
        visited: set[int] = set()
        while curr["relative_uom_id"] is not None and curr["relative_uom_id"] in by_id:
            if curr["id"] in visited:
                break
            visited.add(curr["id"])
            curr = by_id[curr["relative_uom_id"]]
        u["uom_category"] = curr["name"]

    return normalized


def format_conversion_preview(
    uom_name: str,
    relative_factor: float | None,
    relative_uom_name: str | None,
) -> str | None:
    """Build a human-readable conversion preview such as '1 Pack = 6 Units'."""
    if not uom_name or relative_factor is None or not relative_uom_name:
        return None
    qty_str = (
        str(int(relative_factor))
        if float(relative_factor).is_integer()
        else f"{relative_factor:g}"
    )
    return f"1 {uom_name} = {qty_str} {relative_uom_name}"


def detect_excel_uom_counts(rows: list[ParsedRow], uom_col: str | None) -> dict[str, int]:
    """Return distinct non-empty Excel UOM values mapped to their row counts."""
    if not uom_col:
        return {}
    counts: Counter[str] = Counter()
    for row in rows:
        raw = row.data.get(uom_col)
        if raw is None:
            continue
        val = str(raw).strip()
        if val:
            counts[val] += 1
    return dict(counts)


def build_uom_suggestions(
    rows: list[ParsedRow],
    uom_col: str | None,
    raw_odoo_uoms: list[dict[str, Any]],
    saved_entries: list[dict[str, Any]] | None = None,
) -> list[UomMappingEntry]:
    """Suggest Odoo 19 UOM matches for detected Excel UOM values without guessing ratios."""
    counts = detect_excel_uom_counts(rows, uom_col)
    if not counts:
        return []

    odoo_uoms = normalize_odoo_uoms(raw_odoo_uoms)
    by_id = {u["id"]: u for u in odoo_uoms}
    by_name_lower = {u["name"].strip().lower(): u for u in odoo_uoms}
    saved_by_val = {
        str(item["excel_value"]): item for item in (saved_entries or [])
    }

    entries: list[UomMappingEntry] = []
    for excel_val, row_count in counts.items():
        if excel_val in saved_by_val:
            saved = dict(saved_by_val[excel_val])
            saved["row_count"] = row_count
            entries.append(UomMappingEntry(**saved))
            continue

        lower_val = excel_val.lower()
        matched = by_name_lower.get(lower_val)
        reason: str | None = None
        if matched is not None:
            reason = f"Exact match with Odoo UOM '{matched['name']}'."
        elif lower_val in SAFE_UOM_SYNONYMS:
            synonym_target = SAFE_UOM_SYNONYMS[lower_val].lower()
            matched = by_name_lower.get(synonym_target)
            if matched is not None:
                reason = f"Suggested standard unit match '{matched['name']}'."

        if matched is not None:
            rel_name = matched["relative_uom_name"]
            if rel_name is None and matched["relative_uom_id"] in by_id:
                rel_name = by_id[matched["relative_uom_id"]]["name"]
            entries.append(
                UomMappingEntry(
                    excel_value=excel_val,
                    row_count=row_count,
                    action="use_existing",
                    target_uom_id=matched["id"],
                    target_uom_name=matched["name"],
                    uom_category=matched["uom_category"],
                    relative_uom_id=matched["relative_uom_id"],
                    relative_uom_name=rel_name,
                    relative_factor=matched["relative_factor"],
                    conversion_preview=format_conversion_preview(
                        matched["name"],
                        matched["relative_factor"],
                        rel_name,
                    ),
                    status="suggested",
                    suggestion_reason=reason,
                )
            )
        else:
            entries.append(
                UomMappingEntry(
                    excel_value=excel_val,
                    row_count=row_count,
                    action="create_new",
                    new_uom_name=excel_val,
                    status="needs_configuration",
                    suggestion_reason=(
                        "No exact Odoo UOM match. Select an existing UOM or configure "
                        "Reference UOM and Conversion Quantity."
                    ),
                )
            )

    return entries


def validate_and_prepare_uom_mappings(
    detected_counts: dict[str, int],
    submitted_items: list[UomMappingConfirmItem],
    raw_odoo_uoms: list[dict[str, Any]],
    *,
    confirm: bool,
    create_in_odoo: bool,
    odoo_client: OdooClient | None = None,
) -> tuple[list[UomMappingEntry], int]:
    """Validate UOM mappings & Odoo 19 conversions, optionally creating confirmed UOMs."""
    odoo_uoms = normalize_odoo_uoms(raw_odoo_uoms)
    by_id = {u["id"]: u for u in odoo_uoms}
    by_name_lower = {u["name"].strip().lower(): u for u in odoo_uoms}

    submitted_by_val: dict[str, UomMappingConfirmItem] = {}
    for item in submitted_items:
        key = item.excel_value.strip()
        if key in submitted_by_val:
            raise UomMappingValidationError(f"Duplicate UOM mapping entry for '{key}'.")
        submitted_by_val[key] = item

    missing_excel_vals = [v for v in detected_counts if v not in submitted_by_val]
    if missing_excel_vals:
        raise UomMappingValidationError(
            f"Missing UOM mapping configuration for: {', '.join(missing_excel_vals)}."
        )
    unknown_excel_vals = [v for v in submitted_by_val if v not in detected_counts]
    if unknown_excel_vals:
        raise UomMappingValidationError(
            f"Unknown Excel UOM value(s) not present in spreadsheet: {', '.join(unknown_excel_vals)}."
        )

    pending_new_specs: dict[str, tuple[int | None, float]] = {}
    validated_entries: list[UomMappingEntry] = []

    for excel_val, row_count in detected_counts.items():
        item = submitted_by_val[excel_val]

        if item.action == "reject":
            validated_entries.append(
                UomMappingEntry(
                    excel_value=excel_val,
                    row_count=row_count,
                    action="reject",
                    status="rejected",
                    suggestion_reason="Rejected by administrator.",
                )
            )
            continue

        if item.action == "use_existing":
            if item.target_uom_id is None or item.target_uom_id not in by_id:
                raise UomMappingValidationError(
                    f"Selected Odoo UOM ID {item.target_uom_id!r} for '{excel_val}' does not exist."
                )
            target = by_id[item.target_uom_id]
            rel_name = target["relative_uom_name"]
            if rel_name is None and target["relative_uom_id"] in by_id:
                rel_name = by_id[target["relative_uom_id"]]["name"]
            validated_entries.append(
                UomMappingEntry(
                    excel_value=excel_val,
                    row_count=row_count,
                    action="use_existing",
                    target_uom_id=target["id"],
                    target_uom_name=target["name"],
                    uom_category=target["uom_category"],
                    relative_uom_id=target["relative_uom_id"],
                    relative_uom_name=rel_name,
                    relative_factor=target["relative_factor"],
                    conversion_preview=format_conversion_preview(
                        target["name"],
                        target["relative_factor"],
                        rel_name,
                    ),
                    status="confirmed" if confirm else "suggested",
                )
            )
            continue

        # action == "create_new"
        new_name = (item.new_uom_name or "").strip()
        if not new_name:
            raise UomMappingValidationError(
                f"UOM Name is required when creating a new UOM for '{excel_val}'."
            )
        if item.relative_factor is None or not math.isfinite(item.relative_factor) or item.relative_factor <= 0:
            raise UomMappingValidationError(
                f"Conversion quantity (relative_factor) for '{new_name}' must be a positive number."
            )
        factor = float(item.relative_factor)
        rel_id = item.relative_uom_id

        # Enforce Odoo 19 `uom.uom._check_factor`: relative_uom_id required when factor != 1.0
        if factor != 1.0 and rel_id is None:
            raise UomMappingValidationError(
                f"Reference UOM (relative_uom_id) is required for '{new_name}' when conversion quantity != 1."
            )

        rel_name: str | None = None
        resolved_category: str | None = (
            item.uom_category.strip() if item.uom_category and item.uom_category.strip() else None
        )
        if rel_id is not None:
            if rel_id not in by_id:
                raise UomMappingValidationError(
                    f"Reference UOM ID {rel_id} for '{new_name}' was not found in Odoo."
                )
            rel_uom = by_id[rel_id]
            rel_name = rel_uom["name"]
            if rel_name.strip().lower() == new_name.lower():
                raise UomMappingValidationError(
                    f"UOM '{new_name}' cannot reference itself as its Reference UOM."
                )
            ref_category = str(rel_uom.get("uom_category") or rel_name)
            if resolved_category is not None and resolved_category.lower() != ref_category.lower():
                raise UomMappingValidationError(
                    f"Incompatible UOM category: Reference UOM '{rel_name}' belongs to "
                    f"'{ref_category}', not '{resolved_category}'."
                )
            resolved_category = ref_category

        new_name_lower = new_name.lower()

        # Check conflict within the same submission
        if new_name_lower in pending_new_specs:
            prev_rel_id, prev_factor = pending_new_specs[new_name_lower]
            if prev_rel_id != rel_id or not math.isclose(prev_factor, factor, rel_tol=1e-9):
                raise UomMappingValidationError(
                    f"Incompatible conversion definitions for new UOM '{new_name}' in request."
                )
        else:
            pending_new_specs[new_name_lower] = (rel_id, factor)

        # Prevent duplicate UOM creation & incompatible conversions against existing Odoo UOMs
        existing = by_name_lower.get(new_name_lower)
        resolved_existing_id: int | None = None
        if existing is not None:
            same_rel = existing["relative_uom_id"] == rel_id
            same_factor = math.isclose(existing["relative_factor"], factor, rel_tol=1e-9)
            if not (same_rel and same_factor):
                raise UomMappingValidationError(
                    f"Incompatible conversion: UOM '{existing['name']}' already exists in Odoo "
                    f"with relative_factor={existing['relative_factor']} "
                    f"(relative_uom_id={existing['relative_uom_id']})."
                )
            resolved_existing_id = existing["id"]

        validated_entries.append(
            UomMappingEntry(
                excel_value=excel_val,
                row_count=row_count,
                action="use_existing" if resolved_existing_id is not None else "create_new",
                target_uom_id=resolved_existing_id,
                target_uom_name=existing["name"] if existing is not None else None,
                new_uom_name=None if resolved_existing_id is not None else new_name,
                uom_category=resolved_category,
                relative_uom_id=rel_id,
                relative_uom_name=rel_name,
                relative_factor=factor,
                conversion_preview=format_conversion_preview(new_name, factor, rel_name),
                status="confirmed" if confirm else "suggested",
            )
        )

    # Create confirmed new UOMs in Odoo 19 only when explicitly requested after confirmation
    created_count = 0
    if confirm and create_in_odoo and odoo_client is not None:
        created_by_name: dict[str, int] = {}
        for entry in validated_entries:
            if entry.action != "create_new" or entry.target_uom_id is not None:
                continue
            assert entry.new_uom_name is not None
            key = entry.new_uom_name.lower()
            if key in created_by_name:
                entry.target_uom_id = created_by_name[key]
                entry.target_uom_name = entry.new_uom_name
                continue
            new_id = odoo_client.create_uom(
                name=entry.new_uom_name,
                relative_uom_id=entry.relative_uom_id,
                relative_factor=entry.relative_factor or 1.0,
            )
            created_by_name[key] = new_id
            entry.target_uom_id = new_id
            entry.target_uom_name = entry.new_uom_name
            created_count += 1

    return validated_entries, created_count
