import { apiGet } from "./client";
import type { CompaniesResponse } from "../types/import";
export type { Company, CompaniesResponse } from "../types/import";

export function getCompanies(): Promise<CompaniesResponse> {
  return apiGet<CompaniesResponse>("/odoo/companies");
}
