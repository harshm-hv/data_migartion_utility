import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { jobResumeState, safeJobStep, isFinishedStatus, contactStep } from "./jobResume";
import { getImportJob } from "../api/imports";
import type { ContactRole, DryRunReport, ImportDataType, ImportReport, JobState } from "../types/import";
import { ImportWizardContext, STORAGE_KEY, type PersistedWizard, type WizardContextValue, type WizardStep } from "./ImportWizardState";

function readPersisted(): PersistedWizard {
  const fallback: PersistedWizard = { dataType: "products", contactRole: "contact", jobId: null, companyId: null, step: 1, completed: [], report: null, dryRunReport: null };
  try {
    const saved = sessionStorage.getItem(STORAGE_KEY);
    const data = saved ? JSON.parse(saved) as Partial<PersistedWizard> : {};
    const params = new URLSearchParams(window.location.search);
    const requestedStep = Number(params.get("step"));
    return {
      dataType: data.dataType === "contacts" ? "contacts" : "products",
      contactRole: data.contactRole === undefined ? "contact" : data.contactRole,
      jobId: params.get("job_id") || data.jobId || null,
      companyId: data.companyId ?? null,
      step: (requestedStep >= 1 && requestedStep <= 10 ? requestedStep : data.step ?? 1) as WizardStep,
      completed: data.completed ?? [],
      report: data.report ?? null,
      dryRunReport: data.dryRunReport ?? null,
    };
  } catch { return fallback; }
}

export function ImportWizardProvider({ children }: { children: ReactNode }) {
  const [persisted, setPersisted] = useState<PersistedWizard>(readPersisted);
  const [job, setJobState] = useState<JobState | null>(null);
  const [rehydrateError, setRehydrateError] = useState<string | null>(null);
  const isRehydrating = Boolean(persisted.jobId && job?.id !== persisted.jobId && !rehydrateError);

  const syncUrl = useCallback((state: PersistedWizard) => {
    const url = new URL(window.location.href);
    if (state.jobId) url.searchParams.set("job_id", state.jobId); else url.searchParams.delete("job_id");
    url.searchParams.set("step", String(state.step));
    window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
  }, []);
  const update = useCallback((partial: Partial<PersistedWizard>) => {
    setPersisted(current => ({ ...current, ...partial }));
  }, []);

  useEffect(() => {
    const toPersist: PersistedWizard = {
      ...persisted,
      report: persisted.report ? { ...persisted.report, warnings: persisted.report.warnings.slice(0, 100), failures: persisted.report.failures.slice(0, 100), skipped_rows: persisted.report.skipped_rows.slice(0, 100) } : null,
      dryRunReport: persisted.dryRunReport ? { ...persisted.dryRunReport, items: persisted.dryRunReport.items.slice(0, 100) } : null,
    };
    try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(toPersist)); } catch { /* Session storage is best effort when browser quota is exhausted. */ }
    syncUrl(persisted);
  }, [persisted, syncUrl]);

  useEffect(() => {
    // Rehydrate once per job id. Details are authoritative after page reload.
    if (!persisted.jobId || job?.id === persisted.jobId) return;
    let alive = true;
    getImportJob(persisted.jobId).then(detail => {
      if (alive) {
        setJobState(detail);
        const resume = jobResumeState(detail);
        update({
          companyId: detail.company_id,
          dataType: detail.data_type === "contacts" ? "contacts" : "products",
          contactRole: detail.data_type === "contacts" ? detail.contact_role ?? null : "contact",
          step: safeJobStep(detail, persisted.step, persisted.dryRunReport?.job_id),
          report: persisted.report?.job_id === detail.id ? persisted.report : null,
          ...(isFinishedStatus(detail.status) || persisted.step === 10 || !["products", "contacts"].includes(detail.data_type)
            ? resume
            : detail.data_type === "contacts" && [5, 6].includes(persisted.step)
              ? resume : {}),
        });
        setRehydrateError(null);
      }
    }).catch(cause => {
      if (alive) setRehydrateError(cause instanceof Error ? cause.message : "Could not reload this import job.");
    });
    return () => { alive = false; };
  }, [job?.id, persisted.completed, persisted.jobId, persisted.step, persisted.report, persisted.dryRunReport, update]);

  useEffect(() => {
    const syncFromUrl = () => {
      const params = new URLSearchParams(window.location.search);
      const jobId = params.get("job_id");
      const step = Number(params.get("step"));
      update({ ...(jobId && jobId !== persisted.jobId ? { jobId } : {}), ...(step >= 1 && step <= 10 && step !== persisted.step ? { step: job && job.id === jobId ? safeJobStep(job, step as WizardStep, persisted.dryRunReport?.job_id) : step as WizardStep } : {}) });
    };
    window.addEventListener("popstate", syncFromUrl);
    return () => window.removeEventListener("popstate", syncFromUrl);
  }, [job, persisted.jobId, persisted.step, persisted.dryRunReport, update]);

  const setJob = useCallback((next: JobState | null) => {
    setJobState(next);
    update({
      jobId: next?.id ?? null,
      ...(next ? {
        companyId: next.company_id,
        dataType: next.data_type === "contacts" ? "contacts" as const : "products" as const,
        contactRole: next.data_type === "contacts" ? next.contact_role ?? null : "contact" as const,
      } : {}),
    });
  }, [update]);
  const openJob = useCallback((next: JobState) => {
    setJobState(next);
    setRehydrateError(null);
    update({
      jobId: next.id, companyId: next.company_id,
      dataType: next.data_type === "contacts" ? "contacts" : "products",
      contactRole: next.data_type === "contacts" ? next.contact_role ?? null : "contact",
      report: null, dryRunReport: null, ...jobResumeState(next),
    });
  }, [update]);
  const resetSelection = useCallback((partial: { dataType?: ImportDataType; contactRole?: ContactRole }) => {
    setJobState(null);
    setRehydrateError(null);
    update({ ...partial, jobId: null, step: 1, completed: [], report: null, dryRunReport: null });
  }, [update]);
  const setDataType = useCallback((dataType: ImportDataType) => {
    if (dataType !== persisted.dataType) resetSelection({ dataType, contactRole: "contact" });
  }, [persisted.dataType, resetSelection]);
  const setContactRole = useCallback((contactRole: ContactRole) => {
    if (contactRole !== persisted.contactRole) resetSelection({ contactRole });
  }, [persisted.contactRole, resetSelection]);
  const setReport = useCallback((report: ImportReport | null) => update({ report }), [update]);
  const setDryRunReport = useCallback((dryRunReport: DryRunReport | null) => update({ dryRunReport }), [update]);
  const setCompanyId = useCallback((companyId: number | null) => update({ companyId }), [update]);
  const setStep = useCallback((step: WizardStep) => update({ step: persisted.dataType === "contacts" ? contactStep(step) : step }), [persisted.dataType, update]);
  const markComplete = useCallback((step: WizardStep) => update({ completed: [...new Set([...persisted.completed, step])] }), [persisted.completed, update]);
  const resetCompleted = useCallback((steps: WizardStep[]) => update({ completed: steps }), [update]);
  const clearWizard = useCallback(() => {
    setJobState(null);
    setRehydrateError(null);
    const empty: PersistedWizard = { dataType: "products", contactRole: "contact", jobId: null, companyId: null, step: 1, completed: [], report: null, dryRunReport: null };
    sessionStorage.removeItem(STORAGE_KEY);
    setPersisted(empty);
    syncUrl(empty);
  }, [syncUrl]);
  const navigate = useCallback((path: string) => { window.history.pushState({}, "", path); window.dispatchEvent(new PopStateEvent("popstate")); }, []);
  const value = useMemo<WizardContextValue>(() => ({ ...persisted, job, isRehydrating, rehydrateError, setDataType, setContactRole, openJob, setJob, setReport, setDryRunReport, setCompanyId, setStep, markComplete, resetCompleted, clearWizard, navigate }), [persisted, job, isRehydrating, rehydrateError, setDataType, setContactRole, openJob, setJob, setReport, setDryRunReport, setCompanyId, setStep, markComplete, resetCompleted, clearWizard, navigate]);
  return <ImportWizardContext.Provider value={value}>{children}</ImportWizardContext.Provider>;
}
