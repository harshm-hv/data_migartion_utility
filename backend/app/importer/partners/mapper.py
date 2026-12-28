"""Alias-based column mapping engine for Odoo 19 `res.partner`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class PartnerFieldSpec:
    """Metadata and known aliases for an Odoo 19 `res.partner` target field."""

    field: str
    label: str
    data_type: str
    required: bool
    aliases: tuple[str, ...]


# Verified against Odoo 19 `base/models/res_partner.py` and `account/models/partner.py`.
# Note: `mobile` does NOT exist on Odoo 19 `res.partner` and is intentionally excluded.
ODOO_PARTNER_FIELDS: tuple[PartnerFieldSpec, ...] = (
    PartnerFieldSpec(
        field="name",
        label="Name",
        data_type="string",
        required=True,
        aliases=(
            "name",
            "contact name",
            "full name",
            "customer name",
            "vendor name",
            "supplier name",
            "partner name",
            "company name",
        ),
    ),
    PartnerFieldSpec(
        field="company_type",
        label="Company Type",
        data_type="selection",
        required=False,
        aliases=(
            "company_type",
            "company type",
            "partner type",
            "entity type",
            "type",
        ),
    ),
    PartnerFieldSpec(
        field="partner_role",
        label="Contact Role (Contact/Customer/Vendor/Both)",
        data_type="selection",
        required=False,
        aliases=(
            "partner_role",
            "partner role",
            "contact role",
            "role",
            "relationship",
            "customer vendor",
        ),
    ),
    PartnerFieldSpec(
        field="email",
        label="Email",
        data_type="string",
        required=False,
        aliases=(
            "email",
            "e mail",
            "email address",
            "mail",
        ),
    ),
    PartnerFieldSpec(
        field="phone",
        label="Phone",
        data_type="string",
        required=False,
        aliases=(
            "phone",
            "telephone",
            "tel",
            "phone number",
            "work phone",
            "landline",
        ),
    ),
    PartnerFieldSpec(
        field="street",
        label="Street",
        data_type="string",
        required=False,
        aliases=(
            "street",
            "address",
            "address line 1",
            "street address",
        ),
    ),
    PartnerFieldSpec(
        field="street2",
        label="Street 2",
        data_type="string",
        required=False,
        aliases=(
            "street2",
            "address line 2",
        ),
    ),
    PartnerFieldSpec(
        field="city",
        label="City",
        data_type="string",
        required=False,
        aliases=(
            "city",
            "town",
        ),
    ),
    PartnerFieldSpec(
        field="zip",
        label="ZIP / Postal Code",
        data_type="string",
        required=False,
        aliases=(
            "zip",
            "postal code",
            "postcode",
            "pin code",
            "pincode",
        ),
    ),
    PartnerFieldSpec(
        field="state_id",
        label="State",
        data_type="many2one",
        required=False,
        aliases=(
            "state_id",
            "state",
            "province",
            "region",
        ),
    ),
    PartnerFieldSpec(
        field="country_id",
        label="Country",
        data_type="many2one",
        required=False,
        aliases=(
            "country_id",
            "country",
        ),
    ),
    PartnerFieldSpec(
        field="vat",
        label="Tax ID / VAT",
        data_type="string",
        required=False,
        aliases=(
            "vat",
            "tax id",
            "gstin",
            "gst",
            "tin",
        ),
    ),
    PartnerFieldSpec(
        field="ref",
        label="Reference",
        data_type="string",
        required=False,
        aliases=(
            "ref",
            "reference",
            "customer code",
            "vendor code",
            "partner code",
        ),
    ),
    PartnerFieldSpec(
        field="parent_id",
        label="Parent Company",
        data_type="many2one",
        required=False,
        aliases=(
            "parent_id",
            "parent company",
            "related company",
            "company",
            "organization",
        ),
    ),
    PartnerFieldSpec(
        field="category_id",
        label="Tags",
        data_type="many2many",
        required=False,
        aliases=(
            "category_id",
            "tags",
            "tag",
            "categories",
            "labels",
        ),
    ),
    PartnerFieldSpec(
        field="comment",
        label="Notes",
        data_type="text",
        required=False,
        aliases=(
            "comment",
            "notes",
            "internal notes",
            "remarks",
        ),
    ),
)

_MOBILE_HEADER_ALIASES: frozenset[str] = frozenset({
    "mobile",
    "mobile number",
    "mobile no",
    "cell",
    "cell phone",
    "cellphone",
})


def _normalize_header(header: str) -> str:
    """Normalize a column header for alias matching."""
    lowered = header.strip().lower()
    collapsed = re.sub(r"[\s_\-/()]+", " ", lowered)
    return collapsed.strip()


_ALIAS_TO_FIELD: dict[str, str] = {
    _normalize_header(alias): spec.field
    for spec in ODOO_PARTNER_FIELDS
    for alias in spec.aliases
}

SUPPORTED_PARTNER_FIELDS: frozenset[str] = frozenset(
    spec.field for spec in ODOO_PARTNER_FIELDS
)
PARTNER_CONFIRMATION_REQUIRED_FIELDS: tuple[str, ...] = ("name",)


class PartnerMappingValidationError(ValueError):
    """Raised when an administrator-submitted partner column mapping is invalid."""


@dataclass
class PartnerMappingResult:
    """Suggested or confirmed partner column mapping output."""

    suggested_mapping: dict[str, str | None]
    unknown_columns: list[str]
    missing_required_fields: list[str]
    warnings: list[str] = field(default_factory=list)
    requires_confirmation: bool = True


def suggest_partner_column_mappings(headers: list[str]) -> PartnerMappingResult:
    """Suggest `res.partner` mappings without guessing unknowns or auto-mapping Mobile."""
    suggested_mapping: dict[str, str | None] = {}
    unknown_columns: list[str] = []
    warnings: list[str] = []
    assigned_fields: set[str] = set()

    for header in headers:
        norm = _normalize_header(header)

        # Never automatically map Mobile to Phone (Odoo 19 res.partner has no mobile field)
        if norm in _MOBILE_HEADER_ALIASES:
            suggested_mapping[header] = None
            unknown_columns.append(header)
            warnings.append(
                f"Column '{header}' was left unmapped because Odoo 19 res.partner has no "
                "'mobile' field; review and map manually if needed."
            )
            continue

        matched_field = _ALIAS_TO_FIELD.get(norm)
        if matched_field and matched_field not in assigned_fields:
            suggested_mapping[header] = matched_field
            assigned_fields.add(matched_field)
        else:
            suggested_mapping[header] = None
            unknown_columns.append(header)

    required_fields = [spec.field for spec in ODOO_PARTNER_FIELDS if spec.required]
    missing_required = [f for f in required_fields if f not in assigned_fields]

    return PartnerMappingResult(
        suggested_mapping=suggested_mapping,
        unknown_columns=unknown_columns,
        missing_required_fields=missing_required,
        warnings=warnings,
        requires_confirmation=True,
    )


def validate_confirmed_partner_mapping(
    headers: list[str],
    submitted_mapping: dict[str, str | None],
) -> PartnerMappingResult:
    """Validate and normalize an administrator-confirmed `res.partner` column mapping."""
    header_set = set(headers)
    invalid_sources = [col for col in submitted_mapping if col not in header_set]
    if invalid_sources:
        raise PartnerMappingValidationError(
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
        if target not in SUPPORTED_PARTNER_FIELDS:
            raise PartnerMappingValidationError(
                f"Unsupported Odoo res.partner field '{target}' for column '{header}'."
            )
        if target in used_targets:
            raise PartnerMappingValidationError(
                f"Duplicate mapping for Odoo field '{target}' "
                f"(columns '{used_targets[target]}' and '{header}')."
            )
        used_targets[target] = header
        normalized[header] = target

    missing_mandatory = [
        f for f in PARTNER_CONFIRMATION_REQUIRED_FIELDS if f not in used_targets
    ]
    if missing_mandatory:
        raise PartnerMappingValidationError(
            f"Missing required field mapping(s): {', '.join(missing_mandatory)}."
        )

    unknown_columns = [col for col, target in normalized.items() if target is None]
    all_required = [spec.field for spec in ODOO_PARTNER_FIELDS if spec.required]
    missing_required_fields = [f for f in all_required if f not in used_targets]

    return PartnerMappingResult(
        suggested_mapping=normalized,
        unknown_columns=unknown_columns,
        missing_required_fields=missing_required_fields,
        warnings=[],
        requires_confirmation=False,
    )
