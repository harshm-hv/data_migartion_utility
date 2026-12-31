export type ImportDataType = "products" | "contacts";
export type ContactRole = "contact" | "customer" | "vendor" | "both" | null;
export type PartnerField = "name" | "company_type" | "partner_role" | "email" | "phone" | "street" | "street2" | "city" | "zip" | "state_id" | "country_id" | "vat" | "ref" | "parent_id" | "category_id" | "comment";
export type JobStatus = "uploaded" | "mapping_confirmed" | "validated" | "validation_failed" | "dry_run_completed" | "running" | "completed" | "partially_completed" | "completed_with_errors" | "failed" | (string & {});
export type RunStatus = "completed" | "partially_completed" | "completed_with_errors" | "failed";
export type IssueSeverity = "error" | "warning";
export type MappingAction = "use_existing" | "create_new" | "reject";
export type MappingStatus = "suggested" | "needs_configuration" | "confirmed" | "rejected";
export type DryRunAction = "CREATE" | "UPDATE" | "SKIP" | "WARNING" | "ERROR";
export type ProductField = "name" | "default_code" | "barcode" | "categ_id" | "list_price" | "standard_price" | "type" | "uom_id" | "uom_po_id" | "weight" | "description" | "sale_ok" | "purchase_ok";

export interface Company { id: number; name: string; currency_name: string | null }
export interface CompaniesResponse { companies: Company[]; count: number }
export interface OdooUomItem { id: number; name: string; uom_category: string | null; relative_uom_id: number | null; relative_uom_name: string | null; relative_factor: number }
export type OdooUom = OdooUomItem;
export interface OdooUomsResponse { uoms: OdooUomItem[]; count: number }
export interface OdooCategoryItem { id: number; name: string; complete_name: string; parent_id: number | null; parent_name: string | null }
export interface OdooCategoriesResponse { categories: OdooCategoryItem[]; count: number }

export interface FieldMapping {
  suggested_mapping: Record<string, string | null>;
  unknown_columns: string[];
  missing_required_fields: string[];
  requires_confirmation: boolean;
  confirmed: boolean;
}
export type MappingSuggestion = FieldMapping;
export interface ValidationIssue { row_number: number; field: string; sku: string | null; severity: IssueSeverity; message: string }
export interface ValidationReport { is_valid: boolean; total_rows: number; valid_rows: number; error_rows: number; warning_rows: number; error_count: number; warning_count: number; issues: ValidationIssue[] }
export type ValidationSummary = ValidationReport;
export interface ImportSampleRow { [column: string]: unknown }
export interface JobState {
  id: string;
  job_id?: string;
  company_id: number;
  data_type: string;
  contact_role?: ContactRole;
  filename: string;
  file_type: string;
  status: JobStatus;
  sheet_names: string[];
  selected_sheet: string | null;
  headers: string[];
  row_count: number;
  sample_rows: ImportSampleRow[];
  mapping: FieldMapping;
  validation: ValidationReport;
  created_at: string;
  created_count?: number;
  updated_count?: number;
  skipped_count?: number;
  failed_count?: number;
  error_message?: string | null;
  updated_at?: string;
}
export interface ImportUploadResponse extends JobState { id: string }
export interface ImportJobDetail extends JobState { created_count: number; updated_count: number; skipped_count: number; failed_count: number; error_message: string | null; updated_at: string; run_report?: ImportReport | null }
export interface MappingConfirmRequest { mapping: Record<string, string | null> }
export interface MappingConfirmResponse { job_id: string; status: JobStatus; mapping: FieldMapping }
export interface ValidationResponse { job_id: string; status: JobStatus; company_id: number; validation: ValidationReport }
export type JobValidationResponse = ValidationResponse;

export interface UomMappingEntry {
  excel_value: string; row_count: number; action: MappingAction; target_uom_id?: number | null; target_uom_name?: string | null;
  new_uom_name?: string | null; uom_category?: string | null; relative_uom_id?: number | null; relative_uom_name?: string | null;
  relative_factor?: number | null; conversion_preview?: string | null; status: MappingStatus; suggestion_reason?: string | null;
}
export type UomMapping = UomMappingEntry;
export interface UomMappingConfirmItem { excel_value: string; action: MappingAction; target_uom_id?: number | null; new_uom_name?: string | null; uom_category?: string | null; relative_uom_id?: number | null; relative_factor?: number | null }
export interface UomMappingsPayload { mappings: UomMappingConfirmItem[]; confirm?: boolean; create_in_odoo?: boolean }
export interface UomMappingsUpdateResponse { job_id: string; confirmed: boolean; created_uom_count: number; mappings: UomMappingEntry[] }

export interface CategoryMappingEntry {
  excel_value: string; row_count: number; action: "use_existing" | "reject"; target_category_id?: number | null;
  target_category_name?: string | null; target_complete_name?: string | null; status: MappingStatus; suggestion_reason?: string | null;
}
export type CategoryMapping = CategoryMappingEntry;
export interface CategoryMappingsPayload { mappings: Array<{ excel_value: string; action: "use_existing" | "reject"; target_category_id?: number | null }>; confirm?: boolean }
export interface CategoryMappingsUpdateResponse { job_id: string; confirmed: boolean; mappings: CategoryMappingEntry[] }

export interface DryRunItem { row_number: number; action: DryRunAction; product_name: string | null; sku: string | null; matched_odoo_id: number | null; matched_odoo_name: string | null; selected_company_id: number; reason: string; warnings: string[]; fields_to_apply: Record<string, unknown> }
export interface DryRunReport { job_id: string; status: JobStatus; selected_company_id: number; total_rows: number; create_count: number; update_count: number; skip_count: number; warning_count: number; error_count: number; items: DryRunItem[] }
export type DryRunResponse = DryRunReport;
export interface ImportRunFailure { row_number: number; sku: string | null; product_name: string | null; field: string; message: string }
export interface ImportedProductRecord { row_number: number; action: "created" | "updated"; product_tmpl_id: number; sku: string; product_name: string }
export interface ImportReport { job_id: string; status: RunStatus; company_id: number; total_rows: number; created_count: number; updated_count: number; skipped_count: number; failed_count: number; warning_count: number; started_at: string; completed_at: string; skipped_rows: ImportRunFailure[]; failures: ImportRunFailure[]; warnings: ImportRunFailure[]; stored_products?: ImportedProductRecord[] }
export type ImportRunReport = ImportReport;
export interface ImportHistoryEntry { id: string; filename: string; company_id: number; data_type: string; status: JobStatus; total_rows: number; created_count: number; updated_count: number; skipped_count: number; failed_count: number; created_at: string; updated_at: string }
export type ImportHistoryItem = ImportHistoryEntry;
export interface ImportHistoryResponse { items: ImportHistoryEntry[]; total: number; limit: number; offset: number }

export interface UomMappingsResponse { job_id: string; uom_column: string | null; uom_columns: string[]; confirmed: boolean; odoo_uoms: OdooUomItem[]; mappings: UomMappingEntry[] }
export interface CategoryMappingsResponse { job_id: string; category_column: string | null; confirmed: boolean; odoo_categories: OdooCategoryItem[]; mappings: CategoryMappingEntry[] }
export interface ColumnMappingPayload { mapping: Record<string, string | null> }
export type ColumnMappingResponse = MappingConfirmResponse;
