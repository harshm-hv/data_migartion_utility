import { createContext } from "react";
import type { ContactRole, DryRunReport, ImportDataType, ImportReport, JobState } from "../types/import";

export const STORAGE_KEY = "odoo-import-wizard-v1";
export const WIZARD_STEPS = ["Company", "Upload", "Preview", "Field mapping", "UOM mapping", "Categories", "Validation", "Dry run", "Confirm", "Results"] as const;
export type WizardStep = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10;
export interface PersistedWizard { dataType: ImportDataType; contactRole: ContactRole; jobId: string | null; companyId: number | null; step: WizardStep; completed: WizardStep[]; report: ImportReport | null; dryRunReport: DryRunReport | null }
export interface WizardContextValue extends PersistedWizard {
  job: JobState | null;
  isRehydrating: boolean;
  rehydrateError: string | null;
  setDataType: (type: ImportDataType) => void;
  setContactRole: (role: ContactRole) => void;
  openJob: (job: JobState) => void;
  setJob: (job: JobState | null) => void;
  setReport: (report: ImportReport | null) => void;
  setDryRunReport: (report: DryRunReport | null) => void;
  setCompanyId: (id: number | null) => void;
  setStep: (step: WizardStep) => void;
  markComplete: (step: WizardStep) => void;
  resetCompleted: (steps: WizardStep[]) => void;
  clearWizard: () => void;
  navigate: (path: string) => void;
}
export const ImportWizardContext = createContext<WizardContextValue | null>(null);
