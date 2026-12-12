import { apiGet } from "./client";
import type { OdooUomsResponse } from "../types/import";
export type { OdooUom, OdooUomItem, OdooUomsResponse } from "../types/import";

export function getOdooUoms(): Promise<OdooUomsResponse> {
  return apiGet<OdooUomsResponse>("/odoo/uoms");
}
