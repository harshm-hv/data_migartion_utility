import { apiGet, apiPutJson } from "./client";
import type { CategoryMappingsPayload, CategoryMappingsResponse, CategoryMappingsUpdateResponse, ColumnMappingPayload, MappingConfirmResponse, UomMappingsPayload, UomMappingsResponse, UomMappingsUpdateResponse } from "../types/import";

const jobPath = (jobId: string) => `/imports/${encodeURIComponent(jobId)}`;

export function getUomMappings(jobId: string): Promise<UomMappingsResponse> { return apiGet<UomMappingsResponse>(`${jobPath(jobId)}/uom-mappings`); }
export function updateUomMappings(jobId: string, payload: UomMappingsPayload): Promise<UomMappingsUpdateResponse> { return apiPutJson<UomMappingsUpdateResponse, UomMappingsPayload>(`${jobPath(jobId)}/uom-mappings`, payload); }
export function getCategoryMappings(jobId: string): Promise<CategoryMappingsResponse> { return apiGet<CategoryMappingsResponse>(`${jobPath(jobId)}/category-mappings`); }
export function updateCategoryMappings(jobId: string, payload: CategoryMappingsPayload): Promise<CategoryMappingsUpdateResponse> { return apiPutJson<CategoryMappingsUpdateResponse, CategoryMappingsPayload>(`${jobPath(jobId)}/category-mappings`, payload); }

export function updateColumnMapping(jobId: string, payload: ColumnMappingPayload): Promise<MappingConfirmResponse> { return apiPutJson<MappingConfirmResponse, ColumnMappingPayload>(`${jobPath(jobId)}/mapping`, payload); }

export type { CategoryMapping, CategoryMappingEntry, CategoryMappingsPayload, CategoryMappingsResponse, CategoryMappingsUpdateResponse, ColumnMappingPayload, ColumnMappingResponse, FieldMapping, MappingConfirmRequest, MappingConfirmResponse, UomMapping, UomMappingEntry, UomMappingsPayload, UomMappingsResponse, UomMappingsUpdateResponse } from "../types/import";
