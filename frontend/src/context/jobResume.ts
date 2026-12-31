import type { JobState } from "../types/import";
import type { WizardStep } from "./ImportWizardState";

export function isFinishedStatus(status: string) {
  return ["completed", "partially_completed", "completed_with_errors", "failed"].includes(status);
}

export function jobResumeState(job: JobState): { step: WizardStep; completed: WizardStep[] } {
  const contacts = job.data_type === "contacts";
  if (!contacts && job.data_type !== "products") return { step: 3, completed: [1, 2] };
  if (isFinishedStatus(job.status)) return { step: 10, completed: contacts ? [1, 2, 3, 4, 7, 8, 9] : [1, 2, 3, 4, 5, 6, 7, 8, 9] };
  switch (job.status) {
    case "mapping_confirmed":
      return contacts ? { step: 7, completed: [1, 2, 3, 4] } : { step: 5, completed: [1, 2, 3, 4] };
    case "validated":
    case "validation_failed":
      return { step: 7, completed: contacts ? [1, 2, 3, 4] : [1, 2, 3, 4, 5, 6] };
    case "dry_run_completed":
      return { step: 8, completed: contacts ? [1, 2, 3, 4, 7] : [1, 2, 3, 4, 5, 6, 7] };
    case "running":
      return { step: 9, completed: contacts ? [1, 2, 3, 4, 7, 8] : [1, 2, 3, 4, 5, 6, 7, 8] };
    default:
      return { step: 3, completed: [1, 2] };
  }
}

export function contactStep(step: WizardStep): WizardStep {
  return step === 5 || step === 6 ? 7 : step;
}

export function safeJobStep(job: JobState, requested: WizardStep, dryRunJobId?: string | null): WizardStep {
  const validType = ["products", "contacts"].includes(job.data_type);
  if ((!validType && requested > 3)
    || (job.data_type === "contacts" && (requested === 5 || requested === 6))
    || (requested === 10 && !isFinishedStatus(job.status))
    || (requested === 9 && job.status !== "running" && (job.status !== "dry_run_completed" || dryRunJobId !== job.id))
    || (requested === 8 && !["validated", "validation_failed", "dry_run_completed"].includes(job.status))
    || (requested === 7 && !job.mapping.confirmed)) return jobResumeState(job).step;
  return requested;
}
