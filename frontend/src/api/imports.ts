import { apiDownloadBlob, apiGet, apiPostFormData, apiPostJson } from "./client";
import type { ContactRole, ImportDataType, DryRunReport, ImportHistoryResponse, ImportJobDetail, ImportReport, ImportUploadResponse, ValidationResponse } from "../types/import";
export type { DryRunReport, DryRunResponse, ImportHistoryEntry, ImportHistoryItem, ImportHistoryResponse, ImportJobDetail, ImportReport, ImportRunReport, ImportUploadResponse, JobValidationResponse, MappingSuggestion, ValidationIssue, ValidationReport, ValidationResponse, ValidationSummary } from "../types/import";

export async function uploadSpreadsheet(input: { file: File; companyId: number; dataType?: ImportDataType; contactRole?: ContactRole; sheetName?: string | null }): Promise<ImportUploadResponse> {
  const formData = new FormData();
  formData.append("file", input.file);
  formData.append("company_id", String(input.companyId));
  formData.append("data_type", input.dataType ?? "products");
  if (input.dataType === "contacts" && input.contactRole) formData.append("contact_role", input.contactRole);
  if (input.sheetName?.trim()) formData.append("sheet_name", input.sheetName);
  return apiPostFormData<ImportUploadResponse>("/imports/upload", formData);
}

export function getImportJob(jobId: string): Promise<ImportJobDetail> { return apiGet<ImportJobDetail>(`/imports/${encodeURIComponent(jobId)}`); }
export function getImportHistory(params?: { limit?: number; offset?: number }): Promise<ImportHistoryResponse> { return apiGet<ImportHistoryResponse>("/imports", params); }
export function validateImportJob(jobId: string): Promise<ValidationResponse> { return apiPostJson<ValidationResponse>(`/imports/${encodeURIComponent(jobId)}/validate`); }
export function dryRunImportJob(jobId: string): Promise<DryRunReport> { return apiPostJson<DryRunReport>(`/imports/${encodeURIComponent(jobId)}/dry-run`); }
export function runImportJob(jobId: string): Promise<ImportReport> { return apiPostJson<ImportReport, { confirm: boolean }>(`/imports/${encodeURIComponent(jobId)}/run`, { confirm: true }); }
export function downloadImportErrorsCsv(jobId: string, onText?: (text: string) => void): Promise<void> { return apiDownloadBlob(`/imports/${encodeURIComponent(jobId)}/errors.csv`, `import_${jobId}_errors.csv`, onText); }
