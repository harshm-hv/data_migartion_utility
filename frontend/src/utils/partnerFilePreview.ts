import type { ImportSampleRow } from "../types/import";
import { parsePreviewCsv } from "./partnerGuidance";

// Local preview only. The server remains the authority for parsing and validation.
async function workbookRows(file: File, sheetName?: string | null, strictHeaders = false): Promise<ImportSampleRow[]> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const view = new DataView(bytes.buffer);
  let end = bytes.length - 22;
  const minimum = Math.max(0, bytes.length - 65557);
  while (end >= minimum && view.getUint32(end, true) !== 0x06054b50) end--;
  if (end < minimum) throw new Error("Workbook directory unavailable.");
  const entries = new Map<string, { method: number; size: number; offset: number }>();
  let cursor = view.getUint32(end + 16, true);
  const count = view.getUint16(end + 10, true);
  const decoder = new TextDecoder();
  for (let i = 0; i < count; i++) {
    if (view.getUint32(cursor, true) !== 0x02014b50) throw new Error("Invalid workbook directory.");
    const nameLength = view.getUint16(cursor + 28, true);
    const extraLength = view.getUint16(cursor + 30, true);
    const commentLength = view.getUint16(cursor + 32, true);
    const name = decoder.decode(bytes.subarray(cursor + 46, cursor + 46 + nameLength));
    entries.set(name, { method: view.getUint16(cursor + 10, true), size: view.getUint32(cursor + 20, true), offset: view.getUint32(cursor + 42, true) });
    cursor += 46 + nameLength + extraLength + commentLength;
  }
  const xml = async (name: string) => {
    const entry = entries.get(name);
    if (!entry) throw new Error("Workbook part unavailable.");
    const start = entry.offset + 30 + view.getUint16(entry.offset + 26, true) + view.getUint16(entry.offset + 28, true);
    const compressed = bytes.slice(start, start + entry.size);
    const content = entry.method === 0 ? compressed : entry.method === 8
      ? new Uint8Array(await new Response(new Blob([compressed]).stream().pipeThrough(new DecompressionStream("deflate-raw"))).arrayBuffer())
      : null;
    if (!content) throw new Error("Unsupported workbook compression.");
    return new DOMParser().parseFromString(decoder.decode(content), "application/xml");
  };
  const elements = (node: Document | Element, tag: string) => Array.from(node.getElementsByTagNameNS("*", tag));
  const workbook = await xml("xl/workbook.xml");
  const sheets = elements(workbook, "sheet");
  const sheet = sheetName ? sheets.find(s => s.getAttribute("name") === sheetName) : sheets[0];
  if (!sheet) throw new Error("Worksheet unavailable.");
  const relId = sheet.getAttribute("r:id") ?? sheet.getAttributeNS("http://schemas.openxmlformats.org/officeDocument/2006/relationships", "id");
  const relationships = await xml("xl/_rels/workbook.xml.rels");
  const target = elements(relationships, "Relationship").find(r => r.getAttribute("Id") === relId)?.getAttribute("Target");
  if (!target) throw new Error("Worksheet location unavailable.");
  const path = new URL(target, "https://workbook.invalid/xl/").pathname.slice(1);
  const shared = entries.has("xl/sharedStrings.xml") ? elements(await xml("xl/sharedStrings.xml"), "si")
    .map(si => elements(si, "t").map(t => t.textContent ?? "").join("")) : [];
  const sheetDoc = await xml(path);
  const rows = elements(sheetDoc, "row");
  const cells = (row: Element) => elements(row, "c").map(cell => {
    const col = (cell.getAttribute("r") ?? "").replace(/\d+$/, "");
    const kind = cell.getAttribute("t");
    const value = elements(cell, "v")[0]?.textContent ?? "";
    return [col, kind === "s" ? shared[Number(value)] ?? "" : kind === "inlineStr"
      ? elements(cell, "t").map(t => t.textContent ?? "").join("") : value] as const;
  });
  if (!rows.length) return [];
  const headers = new Map(cells(rows[0]).map(([col, value]) => [col, value.trim()]));
  if (strictHeaders && rows.slice(1).some(row => cells(row).some(([col, value]) => !headers.has(col) && Boolean(value)))) {
    throw new Error("A row contains values without a header. Name every column before normalizing.");
  }
  if (strictHeaders && (Array.from(headers.values()).some(h => !h) || new Set(headers.values()).size !== headers.size)) {
    throw new Error("Rename empty or duplicate spreadsheet headers before normalizing.");
  }
  return rows.slice(1).map(row => Object.fromEntries(cells(row).filter(([col]) => headers.has(col))
    .map(([col, value]) => [headers.get(col)!, value]))).filter(row => Object.values(row).some(Boolean));
}

export async function readPartnerPreview(file: File, sheetName?: string | null, strictHeaders = false): Promise<ImportSampleRow[]> {
  if (/\.csv$/i.test(file.name)) {
    const bytes = await file.arrayBuffer();
    let source: string;
    try { source = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
    catch { source = new TextDecoder("windows-1252").decode(bytes); }
    return parsePreviewCsv(source, strictHeaders);
  }
  if (/\.xlsx$/i.test(file.name)) return workbookRows(file, sheetName, strictHeaders);
  return [];
}
