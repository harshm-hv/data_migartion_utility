export const TOUR_STORAGE_KEY = "northstar_import_tour_completed";

export const IMPORT_TOUR = [
  { target: "company", fallback: "step-1", title: "Company & Destination", text: "Choose which Odoo company receives the imported records." },
  { target: "progress", fallback: "progress", title: "Import Progress Sidebar", text: "Follow your current stage here. Contacts have 8 steps and Products have 10." },
  { target: "upload", fallback: "step-2", title: "Upload & Template", text: "Upload an .xlsx or .csv file, or download a sample template. One Contacts upload can contain both companies and child contacts." },
  { target: "mapping", fallback: "step-4", title: "Field Mapping", text: "Match spreadsheet columns to Odoo fields. parent_name links contacts to companies. Keep Tags unmapped unless exact Odoo tags exist." },
  { target: "validation", fallback: "step-7", title: "Validation & Dry Run", text: "Catch errors and preview creates and updates before writing to live Odoo data." },
  { target: "confirm", fallback: "step-9", title: "Confirm & Results", text: "Approve execution, then review the results and download the error report CSV if rows were skipped." },
] as const;

export function shouldOpenTour(storage: Pick<Storage, "getItem">) {
  try { return !storage.getItem(TOUR_STORAGE_KEY); } catch { return true; }
}
export function completeTour(storage: Pick<Storage, "setItem">) {
  try { storage.setItem(TOUR_STORAGE_KEY, "true"); } catch { /* Storage can be unavailable. */ }
}
