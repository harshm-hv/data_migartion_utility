"""Pydantic schemas for spreadsheet upload, mapping, validation, and job detail endpoints."""

from typing import Any, Literal

from pydantic import BaseModel, Field

ImportDataType = Literal["products", "contacts"]
ContactRole = Literal["contact", "customer", "vendor", "both"]


class PartnerRankFieldStatus(BaseModel):
    """Availability and writability metadata for a partner rank field."""

    exists: bool
    readonly: bool
    writable: bool
    type: str | None = None


class MappingSuggestionResponse(BaseModel):
    """Suggested column mappings awaiting explicit administrator confirmation."""

    suggested_mapping: dict[str, str | None]
    unknown_columns: list[str]
    missing_required_fields: list[str]
    requires_confirmation: bool = True
    confirmed: bool = False


class ValidationIssueResponse(BaseModel):
    """Single row-level validation error or warning."""

    row_number: int
    field: str
    sku: str | None = None
    severity: Literal["error", "warning"]
    message: str


class MappingConfirmRequest(BaseModel):
    """Administrator-confirmed Excel-to-Odoo column mapping."""

    mapping: dict[str, str | None]


class MappingConfirmResponse(BaseModel):
    """Response returned after confirming column mappings."""

    job_id: str
    status: str
    mapping: MappingSuggestionResponse


class ValidationSummaryResponse(BaseModel):
    """Summary of row-level validation results."""

    is_valid: bool
    total_rows: int
    valid_rows: int
    error_rows: int
    warning_rows: int
    error_count: int
    warning_count: int
    issues: list[ValidationIssueResponse] = Field(default_factory=list)


class JobValidationResponse(BaseModel):
    """Response returned by POST /imports/{job_id}/validate."""

    job_id: str
    status: str
    company_id: int
    validation: ValidationSummaryResponse


class DryRunRowItem(BaseModel):
    """Row-level classification produced by dry run."""

    row_number: int
    action: Literal["CREATE", "UPDATE", "SKIP", "WARNING", "ERROR"]
    product_name: str | None = None
    sku: str | None = None
    matched_odoo_id: int | None = None
    matched_odoo_name: str | None = None
    selected_company_id: int
    reason: str
    warnings: list[str] = Field(default_factory=list)
    fields_to_apply: dict[str, Any] = Field(default_factory=dict)


class DryRunResponse(BaseModel):
    """Summary and row-level results for POST /imports/{job_id}/dry-run."""

    job_id: str
    status: str
    selected_company_id: int
    total_rows: int
    create_count: int
    update_count: int
    skip_count: int
    warning_count: int = 0
    error_count: int
    items: list[DryRunRowItem] = Field(default_factory=list)


class RunImportRequest(BaseModel):
    """Explicit administrator confirmation payload to execute an import."""

    confirm: bool = False


class ImportRunFailureItem(BaseModel):
    """Individual skipped, failed, or warned row recorded during actual import execution."""

    row_number: int
    sku: str | None = None
    product_name: str | None = None
    field: str
    message: str


class ImportRunReportResponse(BaseModel):
    """Final execution report returned by POST /imports/{job_id}/run."""

    job_id: str
    status: str
    company_id: int
    total_rows: int
    created_count: int
    updated_count: int
    skipped_count: int
    failed_count: int
    warning_count: int = 0
    started_at: str
    completed_at: str
    skipped_rows: list[ImportRunFailureItem] = Field(default_factory=list)
    failures: list[ImportRunFailureItem] = Field(default_factory=list)
    warnings: list[ImportRunFailureItem] = Field(default_factory=list)


class ImportHistoryItem(BaseModel):
    """Summary entry for an import job in GET /imports."""

    id: str
    filename: str
    company_id: int
    data_type: str
    status: str
    total_rows: int
    created_count: int
    updated_count: int
    skipped_count: int
    failed_count: int
    created_at: str
    updated_at: str


class ImportHistoryResponse(BaseModel):
    """Paginated import job history response."""

    items: list[ImportHistoryItem]
    total: int
    limit: int
    offset: int


class UomMappingEntry(BaseModel):
    """Single detected Excel UOM value and its suggested/confirmed Odoo mapping."""

    excel_value: str
    row_count: int
    action: Literal["use_existing", "create_new", "reject"]
    target_uom_id: int | None = None
    target_uom_name: str | None = None
    new_uom_name: str | None = None
    uom_category: str | None = None
    relative_uom_id: int | None = None
    relative_uom_name: str | None = None
    relative_factor: float | None = None
    conversion_preview: str | None = None
    status: Literal["suggested", "needs_configuration", "confirmed", "rejected"]
    suggestion_reason: str | None = None


class UomMappingPreviewResponse(BaseModel):
    """Response for GET /imports/{job_id}/uom-mappings."""

    job_id: str
    uom_column: str | None = None
    confirmed: bool = False
    odoo_uoms: list[dict[str, Any]] = Field(default_factory=list)
    mappings: list[UomMappingEntry] = Field(default_factory=list)


class UomMappingConfirmItem(BaseModel):
    """Admin-submitted mapping or custom conversion for one Excel UOM value."""

    excel_value: str
    action: Literal["use_existing", "create_new", "reject"]
    target_uom_id: int | None = None
    new_uom_name: str | None = None
    uom_category: str | None = None
    relative_uom_id: int | None = None
    relative_factor: float | None = None


class ConfirmUomMappingsRequest(BaseModel):
    """Payload for PUT /imports/{job_id}/uom-mappings."""

    mappings: list[UomMappingConfirmItem]
    confirm: bool = True
    create_in_odoo: bool = False


class ConfirmUomMappingsResponse(BaseModel):
    """Response for PUT /imports/{job_id}/uom-mappings."""

    job_id: str
    confirmed: bool
    created_uom_count: int = 0
    mappings: list[UomMappingEntry]


class CategoryMappingEntry(BaseModel):
    """Single detected Excel category value and its suggested/confirmed Odoo mapping."""

    excel_value: str
    row_count: int
    action: Literal["use_existing", "reject"]
    target_category_id: int | None = None
    target_category_name: str | None = None
    target_complete_name: str | None = None
    status: Literal["suggested", "needs_configuration", "confirmed", "rejected"]
    suggestion_reason: str | None = None


class CategoryMappingPreviewResponse(BaseModel):
    """Response for GET /imports/{job_id}/category-mappings."""

    job_id: str
    category_column: str | None = None
    confirmed: bool = False
    odoo_categories: list[dict[str, Any]] = Field(default_factory=list)
    mappings: list[CategoryMappingEntry] = Field(default_factory=list)


class CategoryMappingConfirmItem(BaseModel):
    """Admin-submitted mapping for one Excel category value."""

    excel_value: str
    action: Literal["use_existing", "reject"]
    target_category_id: int | None = None


class ConfirmCategoryMappingsRequest(BaseModel):
    """Payload for PUT /imports/{job_id}/category-mappings."""

    mappings: list[CategoryMappingConfirmItem]
    confirm: bool = True


class ConfirmCategoryMappingsResponse(BaseModel):
    """Response for PUT /imports/{job_id}/category-mappings."""

    job_id: str
    confirmed: bool
    mappings: list[CategoryMappingEntry]


class ImportUploadResponse(BaseModel):
    """Response returned after uploading and inspecting a spreadsheet."""

    id: str
    company_id: int
    data_type: ImportDataType | str
    contact_role: ContactRole | None = None
    filename: str
    file_type: str
    status: str
    sheet_names: list[str]
    selected_sheet: str | None = None
    headers: list[str]
    row_count: int
    sample_rows: list[dict[str, Any]]
    mapping: MappingSuggestionResponse
    validation: ValidationSummaryResponse
    created_at: str


class ImportJobDetailResponse(ImportUploadResponse):
    """Detailed status and metadata for an import job."""

    created_count: int = 0
    updated_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    error_message: str | None = None
    updated_at: str
