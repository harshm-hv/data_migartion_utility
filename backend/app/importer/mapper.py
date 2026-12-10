"""Alias-based column mapping engine for Odoo 19 `product.template`."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class OdooFieldSpec:
    """Metadata and known aliases for an Odoo 19 `product.template` target field."""

    field: str
    label: str
    data_type: str
    required: bool
    aliases: tuple[str, ...]


# Target fields verified against Odoo 19 `product.template` + `stock` (`type` + `is_storable`).
ODOO_PRODUCT_FIELDS: tuple[OdooFieldSpec, ...] = (
    OdooFieldSpec(
        field="name",
        label="Product Name",
        data_type="string",
        required=True,
        aliases=(
            "name",
            "product name",
            "item name",
            "title",
            "product",
        ),
    ),
    OdooFieldSpec(
        field="default_code",
        label="Internal Reference (SKU)",
        data_type="string",
        required=True,
        aliases=(
            "default_code",
            "sku",
            "sku code",
            "internal reference",
            "product code",
            "item code",
            "part no",
        ),
    ),
    OdooFieldSpec(
        field="barcode",
        label="Barcode",
        data_type="string",
        required=False,
        aliases=(
            "barcode",
            "ean",
            "upc",
            "gtin",
            "ean / upc",
            "ean/upc",
            "ean13",
        ),
    ),
    OdooFieldSpec(
        field="categ_id",
        label="Product Category",
        data_type="many2one",
        required=True,
        aliases=(
            "categ_id",
            "category",
            "product category",
            "product group",
            "dept",
            "group",
        ),
    ),
    OdooFieldSpec(
        field="list_price",
        label="Sales Price",
        data_type="float",
        required=True,
        aliases=(
            "list_price",
            "sales price",
            "selling price",
            "price",
            "mrp",
            "retail price",
            "rate",
        ),
    ),
    OdooFieldSpec(
        field="standard_price",
        label="Cost",
        data_type="float",
        required=False,
        aliases=(
            "standard_price",
            "cost",
            "purchase cost",
            "cost price",
            "unit cost",
            "buy price",
        ),
    ),
    OdooFieldSpec(
        field="type",
        label="Product Type",
        data_type="selection",
        required=False,
        aliases=(
            "type",
            "detailed_type",
            "product type",
            "stock type",
            "item type",
        ),
    ),
    OdooFieldSpec(
        field="uom_id",
        label="Unit of Measure",
        data_type="many2one",
        required=False,
        aliases=(
            "uom_id",
            "unit of measure",
            "uom",
            "unit",
            "measure",
        ),
    ),
    OdooFieldSpec(
        field="weight",
        label="Weight (kg)",
        data_type="float",
        required=False,
        aliases=(
            "weight",
            "weight (kg)",
            "net weight",
            "gross weight",
        ),
    ),
    OdooFieldSpec(
        field="description",
        label="Internal Notes",
        data_type="text",
        required=False,
        aliases=(
            "description",
            "internal notes",
            "notes",
            "remarks",
            "comments",
        ),
    ),
)


def _normalize_header(header: str) -> str:
    """Normalize a column header for alias matching."""
    lowered = header.strip().lower()
    collapsed = re.sub(r"[\s_\-/()]+", " ", lowered)
    return collapsed.strip()


_ALIAS_TO_FIELD: dict[str, str] = {
    _normalize_header(alias): spec.field
    for spec in ODOO_PRODUCT_FIELDS
    for alias in spec.aliases
}


@dataclass
class MappingResult:
    """Suggested column mapping output awaiting administrator confirmation."""

    suggested_mapping: dict[str, str | None]
    unknown_columns: list[str]
    missing_required_fields: list[str]
    requires_confirmation: bool = True


def suggest_column_mappings(headers: list[str]) -> MappingResult:
    """Suggest Odoo field mappings for spreadsheet headers without guessing unknowns."""
    suggested_mapping: dict[str, str | None] = {}
    unknown_columns: list[str] = []
    assigned_fields: set[str] = set()

    for header in headers:
        norm = _normalize_header(header)
        matched_field = _ALIAS_TO_FIELD.get(norm)
        if matched_field and matched_field not in assigned_fields:
            suggested_mapping[header] = matched_field
            assigned_fields.add(matched_field)
        else:
            suggested_mapping[header] = None
            unknown_columns.append(header)

    required_fields = [spec.field for spec in ODOO_PRODUCT_FIELDS if spec.required]
    missing_required = [field for field in required_fields if field not in assigned_fields]

    return MappingResult(
        suggested_mapping=suggested_mapping,
        unknown_columns=unknown_columns,
        missing_required_fields=missing_required,
        requires_confirmation=True,
    )


SUPPORTED_ODOO_FIELDS: frozenset[str] = frozenset(spec.field for spec in ODOO_PRODUCT_FIELDS)
CONFIRMATION_REQUIRED_FIELDS: tuple[str, ...] = ("name", "default_code")


class MappingValidationError(ValueError):
    """Raised when an administrator-submitted column mapping is invalid."""


def validate_confirmed_mapping(
    headers: list[str],
    submitted_mapping: dict[str, str | None],
) -> MappingResult:
    """Validate and normalize an administrator-confirmed column mapping."""
    header_set = set(headers)
    invalid_sources = [col for col in submitted_mapping if col not in header_set]
    if invalid_sources:
        raise MappingValidationError(
            f"Unknown spreadsheet column(s) in mapping: {', '.join(invalid_sources)}"
        )

    normalized: dict[str, str | None] = {}
    used_targets: dict[str, str] = {}

    for header in headers:
        target = submitted_mapping.get(header)
        if target is not None:
            target = target.strip() or None
        if target is None:
            normalized[header] = None
            continue
        if target not in SUPPORTED_ODOO_FIELDS:
            raise MappingValidationError(
                f"Unsupported Odoo field '{target}' for column '{header}'."
            )
        if target in used_targets:
            raise MappingValidationError(
                f"Duplicate mapping for Odoo field '{target}' "
                f"(columns '{used_targets[target]}' and '{header}')."
            )
        used_targets[target] = header
        normalized[header] = target

    missing_mandatory = [
        f for f in CONFIRMATION_REQUIRED_FIELDS if f not in used_targets
    ]
    if missing_mandatory:
        raise MappingValidationError(
            f"Missing required field mapping(s): {', '.join(missing_mandatory)}."
        )

    unknown_columns = [col for col, target in normalized.items() if target is None]
    all_required = [spec.field for spec in ODOO_PRODUCT_FIELDS if spec.required]
    missing_required_fields = [f for f in all_required if f not in used_targets]

    return MappingResult(
        suggested_mapping=normalized,
        unknown_columns=unknown_columns,
        missing_required_fields=missing_required_fields,
        requires_confirmation=False,
    )
