import type { ContactRole, ImportSampleRow } from "../types/import";

type Role = Exclude<ContactRole, null>;
export interface NormalizedPartners {
  rows: ImportSampleRow[];
  headers: string[];
  originalRows: ImportSampleRow[];
  counts: { reordered: number; standardized: number; cleaned: number; review: number; defaulted: number; conflicts: number };
  issues: { row: number; message: string }[];
}
const key = (s: string) => s.trim().toLowerCase().replace(/[\s_-]+/g, "");
const clean = (v: unknown) => {
  const s = String(v ?? "").trim();
  return /^(null|n\/a|none|-)$/i.test(s) ? "" : s;
};
const roleAliases: Record<string, Role> = {
  contact: "contact", general: "contact", directory: "contact",
  customer: "customer", cust: "customer", buyer: "customer", client: "customer",
  vendor: "vendor", supplier: "vendor", supp: "vendor", seller: "vendor",
  both: "both", "c+v": "both", customerandvendor: "both", "customer&vendor": "both",
};
function companyBoolean(value: string): boolean | null {
  if (/^(true|yes|1|company)$/i.test(value)) return true;
  if (/^(false|no|0|person|individual)$/i.test(value)) return false;
  return null;
}

export function normalizePartners(input: ImportSampleRow[], sourceHeaders: string[], role: Role): NormalizedPartners {
  const headers = [...sourceHeaders];
  const find = (...names: string[]) => headers.find(h => names.includes(key(h)));
  const name = find("name"), parent = find("parentname"), roleCol = find("partnerrole") ?? "partner_role";
  const boolCol = find("iscompany"), typeCol = find("companytype") ?? "company_type";
  for (const h of [roleCol, typeCol]) if (!headers.includes(h)) headers.push(h);
  const counts = { reordered: 0, standardized: 0, cleaned: 0, review: 0, defaulted: 0, conflicts: 0 };
  const issues: NormalizedPartners["issues"] = [];
  const records = input.map((source, index) => {
    const row: Record<string, string> = {};
    let cleaned = false, standardized = false;
    const notes: string[] = [];
    for (const h of headers) {
      const raw = String(source[h] ?? "");
      let value = clean(raw);
      if (["phone", "mobile"].includes(key(h)) && /^\+?[\d\s().-]+$/.test(value)) value = value.replace(/[\s().-]/g, "");
      if (key(h) === "gstin" || (key(h) === "vat" && /^[a-z0-9\s]{15}$/i.test(value))) value = value.replace(/\s/g, "").toUpperCase();
      if (value !== raw) cleaned = true;
      row[h] = value;
    }
    const setStandard = (h: string, value: string) => {
      if (row[h] !== value) { row[h] = value; standardized = true; }
    };
    const parentValue = parent ? row[parent].replace(/\s+/g, " ") : "";
    if (parent && row[parent] !== parentValue) { row[parent] = parentValue; cleaned = true; }
    const rawBool = boolCol ? row[boolCol] : "";
    const rawType = row[typeCol];
    let company = companyBoolean(rawBool) ?? companyBoolean(rawType);
    if (rawBool && companyBoolean(rawBool) === null) notes.push("Unrecognized is_company value");
    if (rawType && companyBoolean(rawType) === null) notes.push("Unrecognized company_type value");
    if (rawBool && rawType && companyBoolean(rawBool) !== null && companyBoolean(rawType) !== null
      && companyBoolean(rawBool) !== companyBoolean(rawType)) notes.push("Conflicting company flags");
    if (parentValue) company = false;
    else if (notes.length) company = null;
    if (company === null && !rawBool && !rawType) company = false;
    if (company !== null) {
      if (boolCol) setStandard(boolCol, company ? "TRUE" : "FALSE");
      // company_type is the backend-supported field for is_company.
      setStandard(typeCol, company ? "company" : "person");
    }
    const rawRole = row[roleCol];
    const normalizedRole = rawRole ? roleAliases[rawRole.toLowerCase().replace(/\s+/g, "")] : role;
    if (!rawRole) counts.defaulted++;
    if (normalizedRole) {
      setStandard(roleCol, normalizedRole);
      if ((role === "customer" && ["vendor", "both"].includes(normalizedRole))
        || (role === "vendor" && ["customer", "both"].includes(normalizedRole))) {
        counts.conflicts++; notes.push("Role conflict: " + normalizedRole);
      }
    } else notes.push("Unrecognized partner role");
    return { row, index, company, cleaned, standardized, notes };
  });
  const companies = new Map<string, string[]>();
  for (const record of records) {
    const value = name ? record.row[name].replace(/\s+/g, " ") : "";
    if (record.company && value) companies.set(value.toLowerCase(), [...(companies.get(value.toLowerCase()) ?? []), name ? record.row[name] : value]);
  }
  for (const record of records) {
    if (!parent || !record.row[parent]) continue;
    const matches = companies.get(record.row[parent].toLowerCase()) ?? [];
    if (matches.length !== 1) record.notes.push(matches.length ? "Ambiguous parent_name" : "Parent name not found in sheet");
    else if (record.row[parent] !== matches[0]) { record.row[parent] = matches[0]; record.cleaned = true; }
  }
  const ordered = [...records.filter(r => r.company === true), ...records.filter(r => r.company !== true)];
  ordered.forEach((record, index) => {
    if (record.index !== index) counts.reordered++;
    if (record.cleaned) counts.cleaned++;
    if (record.standardized) counts.standardized++;
    if (record.notes.length) {
      counts.review++;
      issues.push({ row: record.index + 2, message: record.notes.join("; ") });
    }
  });
  return { rows: ordered.map(r => r.row), headers, originalRows: input, counts, issues };
}

export function normalizedCsv(result: Pick<NormalizedPartners, "headers" | "rows">) {
  const quote = (value: unknown) => '"' + String(value ?? "").replaceAll('"', '""') + '"';
  return [result.headers.map(quote).join(","), ...result.rows.map(row => result.headers.map(h => quote(row[h])).join(","))].join("\r\n");
}

export function normalizedFile(original: File, result: NormalizedPartners) {
  return new File(["\uFEFF", normalizedCsv(result)], original.name.replace(/\.[^.]+$/, "") + "_normalized.csv", { type: "text/csv" });
}
