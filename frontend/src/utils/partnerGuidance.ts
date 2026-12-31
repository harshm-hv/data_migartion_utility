import type { ImportSampleRow } from "../types/import";

export const CONTACT_TEMPLATE_HEADERS = ["name", "company_type", "ref", "email", "phone", "street", "street2", "city", "zip", "vat", "partner_role", "parent_name"];
export const CONTACT_TEMPLATE_ROWS = [
  ["Northstar Example Ltd", "company", "ORG-001", "office@example.com", "+1 202 555 0100", "10 Example Street", "", "Washington", "20001", "", "customer", ""],
  ["Alex Morgan", "person", "PER-001", "alex@example.com", "+1 202 555 0101", "10 Example Street", "", "Washington", "20001", "", "contact", "Northstar Example Ltd"],
  ["Harbor Example Supply", "company", "ORG-002", "sales@example.com", "+1 202 555 0102", "20 Example Street", "Suite 2", "Washington", "20002", "", "vendor", ""],
];

export function downloadContactsTemplate() {
  const csv = [CONTACT_TEMPLATE_HEADERS, ...CONTACT_TEMPLATE_ROWS]
    .map(row => row.map(value => '"' + value.replaceAll('"', '""') + '"').join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "contacts_import_template.csv";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

const normalize = (value: string) => value.trim().toLowerCase().replace(/[\s_\-/()]+/g, " ").trim();
const text = (value: unknown) => value == null ? "" : String(value).trim();

export function analyzePartnerRows(rows: ImportSampleRow[], mapping: Record<string, string | null> = {}) {
  const headers = Array.from(new Set(rows.flatMap(row => Object.keys(row))));
  const typeHeaders = headers.filter(h => mapping[h] === "company_type" || ["company type", "entity type"].includes(normalize(h)));
  const parentHeaders = headers.filter(h => mapping[h] === "parent_id" || ["parent ref", "parent id", "parent name"].includes(normalize(h)));
  let company = false;
  let child = false;
  for (const row of rows) {
    const kind = typeHeaders.map(h => text(row[h]).toLowerCase()).find(Boolean);
    if (kind === "company") company = true;
    if ((kind === "person" || kind === "individual") && parentHeaders.some(h => text(row[h]))) child = true;
  }
  const referenceHeaders = headers.filter(h => rows.some(row => /^[a-z][a-z0-9]{0,11}[-_]\d{2,}$/i.test(text(row[h]))));
  return { mixed: company && child, referenceHeaders };
}

export function parentReferenceWarnings(mapping: Record<string, string | null>, referenceHeaders: string[]) {
  return Object.keys(mapping).filter(header => mapping[header] === "parent_id" &&
    (normalize(header).includes("parent ref") || referenceHeaders.includes(header)));
}

export function hasMissingParentMessage(messages: string[]) {
  return messages.some(message => /Parent company .+? was not found in Odoo\./i.test(message));
}

// Read quoted CSV cells, including embedded newlines.
export function parsePreviewCsv(source: string, strictHeaders = false): ImportSampleRow[] {
  const rows: string[][] = [];
  let row: string[] = [], cell = "", quoted = false;
  const input = source.replace(/^\uFEFF/, "");
  for (let i = 0; i < input.length; i++) {
    const ch = input[i];
    if (ch === '"') {
      if (quoted && input[i + 1] === '"') { cell += '"'; i++; }
      else quoted = !quoted;
    } else if (ch === "," && !quoted) { row.push(cell); cell = ""; }
    else if ((ch === "\n" || ch === "\r") && !quoted) {
      row.push(cell); rows.push(row); row = []; cell = "";
      if (ch === "\r" && input[i + 1] === "\n") i++;
    } else cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  const headers = (rows.shift() ?? []).map(h => h.trim());
  if (strictHeaders && (headers.some(h => !h) || new Set(headers).size !== headers.length)) {
    throw new Error("Rename empty or duplicate spreadsheet headers before normalizing.");
  }
  if (strictHeaders && rows.some(values => values.slice(headers.length).some(Boolean))) {
    throw new Error("A row contains values without a header. Name every column before normalizing.");
  }
  return rows.filter(values => values.some(Boolean)).map(values => Object.fromEntries(headers.map((header, i) => [header.trim(), values[i] ?? ""])));
}
