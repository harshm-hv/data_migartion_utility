import type { ValidationReport } from "../types/import";

type Issue = { field: string; message: string; severity?: string };

export function isMissingTagIssue(issue: Issue) {
  return issue.field.toLowerCase() === "category_id" && /was not found in Odoo/i.test(issue.message);
}

export function isTagRecoveryIssue(issue: Issue) {
  return issue.field.toLowerCase() === "category_id" || /partner tag .+? was not found in Odoo/i.test(issue.message);
}

export function validationOutcome(validation: ValidationReport | null, skippedCount: number, hasValidated: boolean): "pass" | "fail" | null {
  if (!validation || !hasValidated) return null;
  return !validation.is_valid || validation.error_rows > 0 || validation.error_count > 0
    || validation.issues.some(issue => issue.severity === "error") || skippedCount > 0 ? "fail" : "pass";
}
