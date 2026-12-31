import { WIZARD_STEPS, type WizardStep } from "../context/ImportWizardState";

export const STEP_HINTS = ["Choose destination", "Add spreadsheet", "Check your data", "Match columns", "Configure units", "Map categories", "Review issues", "Preview changes", "Approve execution", "Job outcome"];
export const STEP_DESCRIPTIONS = [
  "Choose the Odoo company and import data type.",
  "Upload a spreadsheet or download a sample template.",
  "Check the spreadsheet rows before mapping.",
  "Match spreadsheet columns to Odoo fields.",
  "Configure product units of measure.",
  "Match product categories to Odoo categories.",
  "Review validation errors and warnings.",
  "Preview proposed creates, updates and skipped rows.",
  "Approve the import before writing to Odoo.",
  "Review the outcome and download the error report.",
];
export function importProgress(contacts: boolean, completed: WizardStep[]) {
  const steps = WIZARD_STEPS.map((label, index) => ({
    label, n: (index + 1) as WizardStep, hint: STEP_HINTS[index], description: STEP_DESCRIPTIONS[index],
  })).filter(item => !contacts || (item.n !== 5 && item.n !== 6))
    .map((item, index) => ({ ...item, display: index + 1 }));
  const count = steps.filter(item => completed.includes(item.n)).length;
  return { steps, count, total: steps.length, percent: count / steps.length * 100,
    displayStep: (step: WizardStep) => steps.find(item => item.n === step)?.display ?? 1 };
}
