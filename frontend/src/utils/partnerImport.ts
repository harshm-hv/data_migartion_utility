import type { ContactRole, PartnerField } from "../types/import";

export const PARTNER_FIELDS: PartnerField[] = ["name", "company_type", "partner_role", "email", "phone", "street", "street2", "city", "zip", "state_id", "country_id", "vat", "ref", "parent_id", "category_id", "comment"];
export const ROLE_OPTIONS: { value: Exclude<ContactRole, null>; label: string }[] = [
  { value: "contact", label: "Contact" }, { value: "customer", label: "Customer" },
  { value: "vendor", label: "Vendor" }, { value: "both", label: "Both customer and vendor" },
];

export function isMobileHeader(header: string) {
  const normalized = header.trim().toLowerCase().replace(/[\s_\-/()]+/g, " ").trim();
  return ["mobile", "mobile number", "mobile no", "cell", "cell phone", "cellphone"].includes(normalized);
}

// Only sanitize suggestions. Explicit administrator mappings are preserved.
export function partnerSuggestions(headers: string[], mapping: Record<string, string | null>) {
  return Object.fromEntries(headers.map(header => [header, isMobileHeader(header) ? null : mapping[header] ?? null]));
}
