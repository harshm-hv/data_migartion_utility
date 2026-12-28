"""Partner (`res.partner`) column mapping and validation modules."""

from app.importer.partners.mapper import (
    ODOO_PARTNER_FIELDS,
    PartnerMappingResult,
    PartnerMappingValidationError,
    suggest_partner_column_mappings,
    validate_confirmed_partner_mapping,
)
from app.importer.partners.odoo_validator import (
    PartnerDryRunItem,
    PartnerDryRunSummary,
    run_partner_dry_run,
    validate_partners_with_odoo,
)
from app.importer.partners.runner import execute_partner_import
from app.importer.partners.validator import (
    VALID_COMPANY_TYPES,
    VALID_PARTNER_ROLES,
    validate_partner_rows,
)

__all__ = [
    "ODOO_PARTNER_FIELDS",
    "PartnerDryRunItem",
    "PartnerDryRunSummary",
    "PartnerMappingResult",
    "PartnerMappingValidationError",
    "VALID_COMPANY_TYPES",
    "VALID_PARTNER_ROLES",
    "execute_partner_import",
    "run_partner_dry_run",
    "suggest_partner_column_mappings",
    "validate_confirmed_partner_mapping",
    "validate_partner_rows",
    "validate_partners_with_odoo",
]
