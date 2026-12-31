import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { getCompanies } from "../api/companies";
import { ApiError } from "../api/client";
import { downloadImportErrorsCsv, dryRunImportJob, getImportJob, runImportJob, uploadSpreadsheet, validateImportJob } from "../api/imports";
import { getOdooUoms } from "../api/uoms";
import { getCategoryMappings, getUomMappings, updateCategoryMappings, updateColumnMapping, updateUomMappings } from "../api/mappings";
import { Button, EmptyState, ErrorBanner, LoadingOverlay, StatusBadge } from "../components/AppShell";
import { useAsyncAction } from "../hooks/useAsyncAction";
import { useImportWizard } from "../hooks/useImportWizard";
import { type WizardStep } from "../context/ImportWizardState";
import { Tooltip } from "../components/Tooltip";
import { PartnerNormalizer } from "../components/PartnerNormalizer";
import { normalizePartners, normalizedFile, type NormalizedPartners } from "../utils/normalizePartners";
import { ImportTour } from "../components/ImportTour";
import { importProgress } from "../utils/importProgress";
import { isFinishedStatus } from "../context/jobResume";
import { completeTour, shouldOpenTour } from "../utils/importTour";
import { ROLE_OPTIONS } from "../utils/partnerImport";
import { ContactsTemplate, PartnerWorkflowGuidance, ParentRecoveryNotice } from "../components/PartnerGuidance";
import { analyzePartnerRows, hasMissingParentMessage } from "../utils/partnerGuidance";
import { readPartnerPreview } from "../utils/partnerFilePreview";
import type { ImportSampleRow } from "../types/import";
import { ValidationActions, ValidationFooter } from "../components/ValidationActions";
import { TagBlockerCallout, ValidationBadge } from "../components/ValidationGuidance";
import { isMissingTagIssue, isTagRecoveryIssue, validationOutcome } from "../utils/tagValidation";
import { ColumnMappingReview } from "../components/ColumnMappingReview";
import { initialMapping, mappingProblems, canAssignTarget, wireTarget, submissionMapping, isKnownDataType, type MappingDecision, type MappingDraft } from "../utils/fieldMapping";
import type { ContactRole, ImportDataType, CategoryMappingEntry, CategoryMappingsResponse, Company, ImportReport, OdooUomItem, UomMappingEntry, UomMappingsResponse, ValidationReport } from "../types/import";


export default function ImportWizard() {
  return <WizardContent />;
}

function WizardContent() {
  const { job, setJob, report: savedReport, setReport: setSavedReport, dryRunReport: savedDryRun, setDryRunReport: setSavedDryRun, companyId, setCompanyId, dataType, setDataType, contactRole, setContactRole, step, setStep, completed, markComplete, resetCompleted, isRehydrating, rehydrateError, navigate, clearWizard } = useImportWizard();
  const [companies, setCompanies] = useState<Company[]>([]);
  const [companyLoading, setCompanyLoading] = useState(true);
  const [companyError, setCompanyError] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [normalization, setNormalization] = useState<{
    original: File; normalized: File; result: NormalizedPartners; role: Exclude<ContactRole, null>; sheet: string | null; applied: boolean;
  } | null>(null);
  const [sheetName, setSheetName] = useState("");
  const [partnerPreview, setPartnerPreview] = useState<{ file: File; sheet: string; rows: ImportSampleRow[] } | null>(null);
  const [csvRecoveryJobId, setCsvRecoveryJobId] = useState<string | null>(null);
  const [tourOpen, setTourOpen] = useState(() => {
    try { return shouldOpenTour(window.localStorage); } catch { return true; }
  });
  const closeTour = () => {
    try { completeTour(window.localStorage); } catch { /* Storage can be unavailable. */ }
    setTourOpen(false);
  };
  const [focusCategory, setFocusCategory] = useState(false);
  const [mappingEdit, setMappingEdit] = useState<MappingDraft | null>(null);
  const [uoms, setUoms] = useState<OdooUomItem[]>([]);
  const [uomData, setUomData] = useState<UomMappingsResponse | null>(null);
  const [uomDraft, setUomDraft] = useState<Record<string, UomMappingEntry>>({});
  const [uomLoadError, setUomLoadError] = useState<{ jobId: string; message: string } | null>(null);
  const [uomRetry, setUomRetry] = useState(0);
  const [categories, setCategories] = useState<CategoryMappingsResponse | null>(null);
  const [categoryDraft, setCategoryDraft] = useState<Record<string, CategoryMappingEntry>>({});
  const [categoryLoadError, setCategoryLoadError] = useState<{ jobId: string; message: string } | null>(null);
  const [categoryRetry, setCategoryRetry] = useState(0);
  const [validationEdit, setValidationEdit] = useState<{ jobId: string; report: ValidationReport } | null>(null);
  const [error, setError] = useState("");
  const [dragging, setDragging] = useState(false);
  const [allowCreateUoms, setAllowCreateUoms] = useState(false);
  const [issueFilter, setIssueFilter] = useState<"all" | "error" | "warning">("all");
  const [page, setPage] = useState(0);
  const [issuePage, setIssuePage] = useState(0);
  const [dryRunPage, setDryRunPage] = useState(0);
  const [showConfirm, setShowConfirm] = useState(false);
  const [runConflictMessage, setRunConflictMessage] = useState("");
  const [runConflictNeedsRefresh, setRunConflictNeedsRefresh] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const pageSize = 8;
  const jobId = job?.id;
  const isContacts = (job?.data_type ?? dataType) === "contacts";

  useEffect(() => { getCompanies().then(result => { setCompanies(result.companies); setCompanyError(""); }).catch(cause => setCompanyError(cause instanceof Error ? cause.message : "Could not load companies.")).finally(() => setCompanyLoading(false)); }, []);
  const draft = useMemo(() => job ? (mappingEdit?.jobId === job.id && mappingEdit.dataType === job.data_type
    ? mappingEdit : initialMapping(job)) : null, [job, mappingEdit]);
  const problems = job && draft ? mappingProblems(job.headers, draft.mapping, job.data_type) : null;
  const mappingReady = Boolean(job && draft && isKnownDataType(job.data_type) && job.mapping.confirmed
    && problems && !problems.missing.length && !problems.duplicates.length && !problems.invalid.length && !problems.duplicateHeaders.length
    && job.headers.every(header => (draft.mapping[header] ?? null) === (job.mapping.suggested_mapping[header] ?? null)));
  useEffect(() => {
    if (!file || !isContacts) return;
    let active = true;
    readPartnerPreview(file, sheetName || null).then(rows => {
      if (active) setPartnerPreview({ file, sheet: sheetName, rows });
    }).catch(() => { /* Fall back to the server's sample rows after upload. */ });
    return () => { active = false; };
  }, [file, sheetName, isContacts]);
  const partnerAnalysis = useMemo(() => {
    if (!isContacts) return { mixed: false, referenceHeaders: [] as string[] };
    const rows = file && partnerPreview?.file === file && partnerPreview.sheet === sheetName
      ? partnerPreview.rows : !file || job?.filename === file.name ? job?.sample_rows ?? [] : [];
    return analyzePartnerRows(rows, draft?.mapping);
  }, [isContacts, file, partnerPreview, sheetName, job, draft]);
  const validation = job ? (validationEdit?.jobId === job.id ? validationEdit.report : job.validation) : null;
  const report = job && savedReport?.job_id === job.id ? savedReport : job && ["completed", "partially_completed", "completed_with_errors", "failed"].includes(job.status) ? { job_id: job.id, status: job.status as ImportReport["status"], company_id: job.company_id, total_rows: job.row_count, created_count: job.created_count ?? 0, updated_count: job.updated_count ?? 0, skipped_count: job.skipped_count ?? 0, failed_count: job.failed_count ?? 0, warning_count: 0, started_at: job.created_at, completed_at: job.updated_at ?? job.created_at, skipped_rows: [], failures: [], warnings: [] } satisfies ImportReport : null;
  const skippedRows = job && savedReport?.job_id === job.id ? savedReport.skipped_rows : [];
  const hasValidated = Boolean(job && ["validated", "validation_failed", "dry_run_completed", "running", "completed", "partially_completed", "completed_with_errors", "failed"].includes(job.status));
  const validationResult = validationOutcome(validation, skippedRows.length, hasValidated);
  const tagBlocker = isContacts && hasValidated && ((validation?.issues ?? [])
    .some(issue => issue.severity !== "warning" && isMissingTagIssue(issue)) || skippedRows.some(isMissingTagIssue));
  const tagRecovery = isContacts && (skippedRows.some(isTagRecoveryIssue)
    || (savedReport?.job_id !== job?.id && Boolean(job && ["completed", "partially_completed", "completed_with_errors", "failed"].includes(job.status))
      && (validation?.issues ?? []).some(isTagRecoveryIssue)));
  const dryRun = job && savedDryRun?.job_id === job.id ? savedDryRun : null;
  const isFinished = Boolean(job && ["completed", "partially_completed", "completed_with_errors", "failed"].includes(job.status));
  const runPrerequisiteReason = !dryRun ? "A successful dry run is required before final import." : job?.status !== "dry_run_completed" ? `This job is currently "${job?.status ?? "unknown"}"; the backend requires "dry_run_completed" before it can run.` : runConflictNeedsRefresh ? "The previous run request returned 409. Refresh the job status before another attempt." : "";

  const normalizeAction = useAsyncAction(async () => {
    if (!file || !contactRole) throw new Error("Select a file and contact role first.");
    const original = normalization?.normalized === file ? normalization.original : file;
    const sheet = normalization?.normalized === file ? normalization.sheet : sheetName || null;
    const rows = await readPartnerPreview(original, sheet, true);
    if (!rows.length) throw new Error("No rows could be read from this worksheet.");
    const headers = Array.from(new Set(rows.flatMap(row => Object.keys(row))));
    const result = normalizePartners(rows, headers, contactRole);
    setNormalization({ original, normalized: normalizedFile(original, result), result, role: contactRole, sheet, applied: false });
  });

  const uploadAction = useAsyncAction(async (selected: File, selectedSheet: string | null = null) => {
    if (!companyId) throw new Error("Select a company before uploading.");
    setMappingEdit(null); setCsvRecoveryJobId(null);
    const result = await uploadSpreadsheet({ file: selected, companyId, dataType, contactRole, sheetName: selectedSheet });
    setJob(result); setFile(selected); setSheetName(selectedSheet ?? result.selected_sheet ?? result.sheet_names[0] ?? ""); setMappingEdit(initialMapping(result)); setValidationEdit({ jobId: result.id, report: result.validation }); setSavedReport(null); setSavedDryRun(null); setUomData(null); setUomDraft({}); setUomLoadError(null); setCategories(null); setCategoryDraft({}); setCategoryLoadError(null); setRunConflictMessage(""); setRunConflictNeedsRefresh(false); setPage(0); resetCompleted([1, 2]); setStep(3); setError("");
    return result;
  });
  const applyNormalizedFile = async () => {
    if (!normalization || normalization.role !== contactRole) return;
    if (step === 3) {
      const uploaded = await uploadAction.run(normalization.normalized);
      if (!uploaded) return;
    } else setFile(normalization.normalized);
    setNormalization({ ...normalization, applied: true });
  };
  const resetNormalization = async () => {
    if (!normalization) return;
    if (step === 3 && normalization.applied) {
      const uploaded = await uploadAction.run(normalization.original, normalization.sheet);
      if (!uploaded) return;
    } else {
      setFile(normalization.original);
      setSheetName(normalization.sheet ?? "");
    }
    setNormalization(null);
    normalizeAction.clearError();
  };
  const normalizationPanel = isContacts && (step === 2 || step === 3) && <PartnerNormalizer
    roleLabel={ROLE_OPTIONS.find(option => option.value === contactRole)?.label ?? "Contact"}
    available={Boolean(file && contactRole)} pending={normalizeAction.isPending || uploadAction.isPending}
    result={normalization?.role === contactRole ? normalization.result : null}
    applied={Boolean(normalization?.applied)} onNormalize={() => void normalizeAction.run()}
    onUse={() => void applyNormalizedFile()} onReset={() => void resetNormalization()} />;

  const mappingAction = useAsyncAction(async () => {
    if (!job || !draft || !isKnownDataType(job.data_type)) throw new Error("Upload a supported spreadsheet first.");
    const issues = mappingProblems(job.headers, draft.mapping, job.data_type);
    if (issues.missing.length || issues.invalid.length || issues.duplicateHeaders.length) throw new Error("Resolve mapping problems before confirming.");
    await updateColumnMapping(job.id, { mapping: submissionMapping(draft) });
    const refreshed = await getImportJob(job.id);
    setJob(refreshed); setMappingEdit(initialMapping(refreshed)); setFocusCategory(false); setValidationEdit(null);
    setSavedDryRun(null); setSavedReport(null); resetCompleted([1, 2, 3, 4]); setStep(job.data_type === "contacts" ? 7 : 5);
  });
  const uomAction = useAsyncAction(async () => {
    if (!job || !uomData) throw new Error("Load the UOM suggestions before saving.");
    const payload = uomData.mappings.map(item => {
      const draft = uomDraft[item.excel_value] ?? item;
      return { excel_value: item.excel_value, action: draft.action, ...(draft.action === "use_existing" ? { target_uom_id: draft.target_uom_id ?? undefined } : {}), ...(draft.action === "create_new" ? { new_uom_name: draft.new_uom_name ?? "", uom_category: draft.uom_category ?? "", relative_uom_id: draft.relative_uom_id ?? undefined, relative_factor: draft.relative_factor ?? undefined } : {}) };
    });
    const saved = await updateUomMappings(job.id, { mappings: payload, confirm: true, create_in_odoo: allowCreateUoms });
    setUomData({ ...uomData, confirmed: saved.confirmed, mappings: saved.mappings });
    markComplete(5); setStep(6);
  });
  const categoryAction = useAsyncAction(async () => {
    if (!job || !categories) throw new Error("Load category suggestions before saving.");
    const payload = categories.mappings.map(item => { const draft = categoryDraft[item.excel_value] ?? item; return { excel_value: item.excel_value, action: draft.action, ...(draft.action === "use_existing" ? { target_category_id: draft.target_category_id ?? undefined } : {}) }; });
    const saved = await updateCategoryMappings(job.id, { mappings: payload, confirm: true });
    setCategories({ ...categories, confirmed: saved.confirmed, mappings: saved.mappings }); markComplete(6); setStep(7);
  });
  const validateAction = useAsyncAction(async () => {
    if (!job || !mappingReady) throw new Error("Confirm the field mappings before validation.");
    const result = await validateImportJob(job.id); setSavedDryRun(null); setSavedReport(null); setValidationEdit({ jobId: job.id, report: result.validation }); setIssuePage(0); setJob({ ...job, status: result.status, validation: result.validation }); markComplete(7); setStep(isContacts ? 7 : 8);
  });
  const dryRunAction = useAsyncAction(async () => {
    if (!job || !mappingReady || !["validated", "validation_failed", "dry_run_completed"].includes(job.status)) throw new Error("Confirm mappings and validate this job before running a dry run.");
    const result = await dryRunImportJob(job.id); setSavedDryRun(result); setDryRunPage(0); setJob({ ...job, status: result.status }); markComplete(8); setStep(9);
  });
  const runAction = useAsyncAction(async () => {
    if (!job || !mappingReady || job.status !== "dry_run_completed" || !dryRun || !["products", "contacts"].includes(job.data_type)) throw new Error("A completed dry run is required.");
    try {
      const result = await runImportJob(job.id);
      setSavedReport(result); setJob({ ...job, status: result.status, created_count: result.created_count, updated_count: result.updated_count, skipped_count: result.skipped_count, failed_count: result.failed_count });
      setRunConflictMessage(""); setRunConflictNeedsRefresh(false); markComplete(9); setStep(10); setShowConfirm(false);
    } catch (cause) {
      if (!(cause instanceof ApiError) || cause.status !== 409) throw cause;
      setShowConfirm(false);
      try {
        const latest = await getImportJob(job.id);
        setJob(latest);
        setSavedReport(null);
        const finished = ["completed", "partially_completed", "completed_with_errors", "failed"].includes(latest.status);
        if (finished) {
          setRunConflictNeedsRefresh(false);
          setRunConflictMessage(`This import has already finished with status “${latest.status}”. The latest job details are loaded below. Repeat execution is disabled; review the results and download the Error CSV if needed.`);
          markComplete(9); setStep(10);
        } else {
          setRunConflictNeedsRefresh(true);
          setRunConflictMessage(`The backend rejected this run request: ${cause.message} Latest job status: “${latest.status}”. Refresh status before deciding whether to retry.`);
        }
      } catch (refreshCause) {
        setRunConflictNeedsRefresh(true);
        setRunConflictMessage(`The backend rejected this run request (${cause.message}), and the latest job status could not be loaded${refreshCause instanceof Error ? `: ${refreshCause.message}` : "."} Refresh the job status before trying again.`);
      }
    }
  });
  const refreshConflictAction = useAsyncAction(async () => {
    if (!job) throw new Error("No import job to refresh.");
    const latest = await getImportJob(job.id);
    setJob(latest);
    setSavedReport(null);
    const finished = ["completed", "partially_completed", "completed_with_errors", "failed"].includes(latest.status);
    if (finished) {
      setRunConflictNeedsRefresh(false);
      setRunConflictMessage(`This import has already finished with status “${latest.status}”. The latest job details are loaded below. Repeat execution is disabled; review the results and download the Error CSV if needed.`);
      markComplete(9); setStep(10);
    } else {
      setRunConflictNeedsRefresh(latest.status !== "dry_run_completed");
      setRunConflictMessage(`Latest job status: “${latest.status}”. ${latest.status === "dry_run_completed" ? "The backend still reports a completed dry run; review the state before deciding whether to retry." : "The backend does not currently allow final execution for this status."}`);
    }
  });
  const downloadAction = useAsyncAction(async () => {
    if (!job) throw new Error("No import job to download.");
    await downloadImportErrorsCsv(job.id, isContacts ? text => {
      if (hasMissingParentMessage([text])) setCsvRecoveryJobId(job.id);
    } : undefined);
  });

  useEffect(() => {
    if (step !== 5 || !jobId || job?.data_type !== "products") return;
    let active = true;
    Promise.all([getOdooUoms(), getUomMappings(jobId)]).then(([unitResult, mappingResult]) => {
      if (!active) return;
      setUoms(unitResult.uoms); setUomData(mappingResult); setUomLoadError(null);
      setUomDraft(Object.fromEntries(mappingResult.mappings.map(entry => [entry.excel_value, { ...entry }])));
    }).catch(cause => { if (active) setUomLoadError({ jobId, message: cause instanceof Error ? cause.message : "Could not load unit mappings." }); });
    return () => { active = false; };
  }, [step, jobId, job?.data_type, uomRetry]);
  useEffect(() => {
    if (step !== 6 || !jobId || job?.data_type !== "products") return;
    let active = true;
    getCategoryMappings(jobId).then(result => { if (active) { setCategories(result); setCategoryDraft(Object.fromEntries(result.mappings.map(entry => [entry.excel_value, { ...entry }]))); setCategoryLoadError(null); } })
      .catch(cause => { if (active) setCategoryLoadError({ jobId, message: cause instanceof Error ? cause.message : "Could not load category mappings." }); });
    return () => { active = false; };
  }, [step, jobId, job?.data_type, categoryRetry]);

  const goStep = (next: WizardStep) => {
    const previous = isContacts && next === 7 ? 4 : next - 1 as WizardStep;
    if (next > 4 && !mappingReady) return;
    if (next <= step || completed.includes(previous)) { setStep(next); setError(""); }
  };
  const next = (current: WizardStep) => { markComplete(current); setStep(Math.min(10, current + 1) as WizardStep); setError(""); };
  const setFileFromInput = (selected: File | null) => { if (!selected) return; setError(""); setNormalization(null); normalizeAction.clearError(); if (!/\.(xlsx|csv)$/i.test(selected.name)) { setError("This file type isn’t supported by the API. Choose a .xlsx or .csv file."); return; } setSheetName(""); setFile(selected); };
  const onDrop = (event: DragEvent<HTMLDivElement>) => { event.preventDefault(); setDragging(false); setFileFromInput(event.dataTransfer.files[0] ?? null); };
  const changeMapping = (column: string, field: string | null, decision?: MappingDecision) => {
    if (!job || !draft) return;
    if (field && !canAssignTarget(job.data_type, field)) return;
    const decisions = { ...draft.decisions };
    if (decision) decisions[column] = decision;
    else delete decisions[column];
    setMappingEdit({ ...draft, mapping: { ...draft.mapping, [column]: field }, decisions,
      preferredSources: field ? { ...draft.preferredSources, [wireTarget(job.data_type, field)]: column } : draft.preferredSources });
    setSavedDryRun(null);
    setSavedReport(null);
    resetCompleted([1, 2, 3]);
  };
  const changeUom = (key: string, value: Partial<UomMappingEntry>) => setUomDraft(current => { const initial = current[key] ?? uomData?.mappings.find(item => item.excel_value === key); return initial ? { ...current, [key]: { ...initial, ...value } } : current; });
  const changeCategory = (key: string, value: Partial<CategoryMappingEntry>) => setCategoryDraft(current => { const initial = current[key] ?? categories?.mappings.find(item => item.excel_value === key); return initial ? { ...current, [key]: { ...initial, ...value } } : current; });
  const currentJob = job;
  const currentSheet = currentJob?.selected_sheet ?? currentJob?.sheet_names[0] ?? "";

  const commonErrors = [normalizeAction.error?.message, error, rehydrateError, uploadAction.error?.message, mappingAction.error?.message, uomAction.error?.message, categoryAction.error?.message, validateAction.error?.message, dryRunAction.error?.message, runAction.error?.message, refreshConflictAction.error?.message, downloadAction.error?.message].filter(Boolean);
  const issueRows = validation?.issues.filter(issue => issueFilter === "all" || issue.severity === issueFilter) ?? [];
  const detailPageSize = 10;
  const issuePageCount = Math.max(1, Math.ceil(issueRows.length / detailPageSize));
  const visibleIssues = issueRows.slice(issuePage * detailPageSize, (issuePage + 1) * detailPageSize);
  const dryRunItems = dryRun?.items ?? [];
  const dryRunPageCount = Math.max(1, Math.ceil(dryRunItems.length / detailPageSize));
  const visibleDryRunItems = dryRunItems.slice(dryRunPage * detailPageSize, (dryRunPage + 1) * detailPageSize);
  const pagedSample = currentJob?.sample_rows.slice(page * pageSize, (page + 1) * pageSize) ?? [];
  const samplePageCount = Math.max(1, Math.ceil((currentJob?.sample_rows.length ?? 0) / pageSize));
  const displayCompleted: WizardStep[] = job && isFinishedStatus(job.status) ? [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] : completed;
  const progress = importProgress(isContacts, displayCompleted);
  const displayNumber = (n: WizardStep) => String(progress.displayStep(n)).padStart(2, "0");

  if (isRehydrating) return <div className="content-wrap"><LoadingOverlay label="Restoring your import" /></div>;

  return <div className="wizard-layout">
    <aside className="wizard-sidebar"><div className="wizard-sidebar-title"><span className="workflow-icon">✧</span><div><strong>{isContacts ? "New contacts import" : "New product import"}</strong><small>{currentJob ? `Job ${currentJob.id.slice(0, 8)}` : "Guided workflow"}</small></div></div>
      <button type="button" className="guide-button" onClick={() => setTourOpen(true)}>? Guide</button>
      <div data-tour="progress"><div className="progress-overline">IMPORT PROGRESS <span>{progress.count}/{progress.total}</span></div>
      <div className="progress-track" role="progressbar" aria-label="Import progress" aria-valuemin={0} aria-valuemax={progress.total} aria-valuenow={progress.count}><i style={{ width: `${progress.percent}%` }} /></div></div>
      <nav className="step-nav" aria-label="Import steps">{progress.steps.map(({ label, n, hint, display, description }) => {
        const done = displayCompleted.includes(n);
        const disabled = (n > 4 && !mappingReady) || (n > step && !completed.includes(n - 1 as WizardStep) && !(isContacts && n === 7 && completed.includes(4)));
        return <Tooltip key={n} text={description} block focusable={disabled}><button data-tour={`step-${n}`} className={`step-link ${step === n ? "selected" : ""} ${done ? "done" : ""}`} onClick={() => goStep(n)} disabled={disabled} aria-current={step === n ? "step" : undefined}>
          <span className="step-number">{String(display).padStart(2, "0")}</span><span><strong>{label}</strong><small>{hint}</small></span>
        </button></Tooltip>;
      })}</nav>
      <div className="secure-note"><span>◈</span><div><strong>Secure by design</strong><p>Credentials stay on your backend. This browser stores workflow state only for this session.</p></div></div>
    </aside>
    <section className="wizard-main"><div className="wizard-header"><div className="eyebrow">IMPORT WORKFLOW <span className="crumb-slash">/</span> STEP {displayNumber(step)}</div><div className="wizard-header-right">{currentJob && <><span className="job-ref">JOB {currentJob.id.slice(0, 8).toUpperCase()}</span>{step === 7 && isContacts ? <ValidationBadge outcome={validationResult} /> : <StatusBadge status={currentJob.status} />}</>}</div></div>
      {commonErrors.map((message, index) => <ErrorBanner key={`${message}-${index}`} onClose={() => { setError(""); uploadAction.clearError(); mappingAction.clearError(); uomAction.clearError(); categoryAction.clearError(); validateAction.clearError(); dryRunAction.clearError(); runAction.clearError(); refreshConflictAction.clearError(); downloadAction.clearError(); }}>{message}</ErrorBanner>)}
      {step === 1 && <section className="step-panel"><StepTitle tour="company" number={displayNumber(1)} title="Choose your destination" subtitle="Select the Odoo company and data type for this import." /><div className="form-field"><label>ODOO COMPANY <span className="required">*</span></label>{companyLoading ? <LoadingOverlay label="Loading companies" /> : companyError ? <ErrorBanner>{companyError}</ErrorBanner> : <select value={companyId ?? ""} onChange={event => setCompanyId(event.target.value ? Number(event.target.value) : null)}><option value="">Select a company…</option>{companies.map(company => <option key={company.id} value={company.id}>{company.name}{company.currency_name ? ` · ${company.currency_name}` : ""}</option>)}</select>}<small>Companies are loaded live from your configured Odoo instance.</small></div><div className="form-field"><label htmlFor="data-type">DATA TYPE</label>
        <select id="data-type" value={dataType} onChange={event => setDataType(event.target.value as ImportDataType)}>
          <option value="products">Products</option><option value="contacts">Contacts</option>
        </select></div>
        {dataType === "contacts" && <div className="form-field"><label htmlFor="contact-role">CONTACT ROLE</label>
          <select id="contact-role" value={contactRole ?? ""} onChange={event => { setNormalization(null); setContactRole((event.target.value || null) as ContactRole); }}>
            {contactRole === null && <option value="">Select a role…</option>}
            {ROLE_OPTIONS.map(role => <option key={role.value} value={role.value}>{role.label}</option>)}
          </select>
          <small>A populated partner_role column overrides this default for each row.</small>
        </div>}
        <div className="step-actions"><span className="muted-note">Step 1 of {progress.total} · Company selection</span><Button disabled={!companyId || companyLoading || (dataType === "contacts" && !contactRole)} onClick={() => next(1)}>Continue <span>→</span></Button></div></section>}
      {step === 2 && <section className="step-panel"><StepTitle tour="upload" number={displayNumber(2)} title="Upload your spreadsheet" subtitle={isContacts ? "Add a contacts workbook or CSV to get started." : "Add a product workbook or comma-separated file to get started."} />
        <div className={`drop-zone ${dragging ? "dragging" : ""}`} onDragOver={event => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={onDrop} onClick={() => inputRef.current?.click()} role="button" tabIndex={0} onKeyDown={event => { if (event.key === "Enter" || event.key === " ") inputRef.current?.click(); }}><input ref={inputRef} type="file" accept=".xlsx,.csv,.xls" hidden onChange={event => setFileFromInput(event.target.files?.[0] ?? null)} /><span className="upload-cloud">↑</span><strong>Drop your file here, or <em>browse</em></strong><small>Accepted by the API: .XLSX and .CSV · Maximum size is enforced by the server</small><small className="format-unavailable">.XLS files are not supported by this backend.</small></div>
        {isContacts && <><ContactsTemplate /><PartnerWorkflowGuidance /></>}
        {normalizationPanel}
        {file && <div className="selected-file"><span className="file-mini">▤</span><div><strong>{file.name}</strong><small>{formatBytes(file.size)} · Ready to upload</small></div><button aria-label="Remove selected file" onClick={() => { setFile(null); setNormalization(null); }}>×</button></div>}
        {uploadAction.isPending && <div className="upload-progress"><div className="progress-label"><span>Uploading and analyzing spreadsheet</span><span className="loading-dots">● ● ●</span></div><div className="progress-bar"><i /></div><small>Parsing columns and generating field suggestions…</small></div>}
        <div className="step-actions"><Button variant="secondary" onClick={() => setStep(1)}>← Back</Button><Button disabled={!file || !companyId || uploadAction.isPending} onClick={() => file && void uploadAction.run(file)}>{uploadAction.isPending ? "Uploading…" : "Upload spreadsheet →"}</Button></div>
      </section>}
      {step === 3 && currentJob && <section className="step-panel wide-panel"><StepTitle number={displayNumber(3)} title="Preview your data" subtitle="Make sure the spreadsheet has been parsed as expected before mapping fields." /><div className="preview-meta"><div className="preview-stat"><small>FILE</small><strong>▤ {currentJob.filename}</strong></div><div className="preview-stat"><small>RECORDS</small><strong>{currentJob.row_count.toLocaleString()} rows</strong></div><div className="preview-stat"><small>COLUMNS</small><strong>{currentJob.headers.length} detected</strong></div><div className="preview-stat"><small>PARSE STATUS</small><StatusBadge status={currentJob.status} /></div></div>
        {currentJob.sheet_names.length > 1 && <div className="sheet-control"><label htmlFor="sheet-select">WORKSHEET</label><select id="sheet-select" value={sheetName || currentSheet} onChange={event => { setSheetName(event.target.value); setNormalization(null); }}>{currentJob.sheet_names.map(name => <option key={name}>{name}</option>)}</select><span>Re-upload to process a different worksheet.</span><Button variant="secondary" disabled={!file || (sheetName || currentSheet) === currentJob.selected_sheet || uploadAction.isPending} onClick={() => file && void uploadAction.run(file, sheetName || currentSheet)}>Reprocess sheet</Button></div>}
        {isContacts && partnerAnalysis.mixed && <PartnerWorkflowGuidance />}
        {normalizationPanel}
        <div className="table-shell preview-table"><table><thead><tr><th>#</th>{currentJob.headers.map(header => <th key={header}>{header}</th>)}</tr></thead><tbody>{pagedSample.map((row, rowIndex) => <tr key={rowIndex}><td className="row-index">{page * pageSize + rowIndex + 1}</td>{currentJob.headers.map(header => <td key={header}>{String(row[header] ?? "—")}</td>)}</tr>)}</tbody></table></div><div className="pagination compact"><span>Preview rows {currentJob.sample_rows.length ? page * pageSize + 1 : 0}–{Math.min((page + 1) * pageSize, currentJob.sample_rows.length)} of {currentJob.sample_rows.length} sample rows <i>·</i> {currentJob.row_count.toLocaleString()} total</span><div><Button variant="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>←</Button><span className="page-indicator">{page + 1} / {samplePageCount}</span><Button variant="secondary" disabled={page + 1 >= samplePageCount} onClick={() => setPage(page + 1)}>→</Button></div></div>
        <div className="step-actions"><Button variant="secondary" onClick={() => setStep(2)}>← Back</Button><Button onClick={() => next(3)}>Looks good, continue →</Button></div></section>}
      {step === 3 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
      {step === 4 && currentJob && draft && <section className="step-panel wide-panel">
        <StepTitle tour="mapping" number={displayNumber(4)} title="Map your spreadsheet fields" subtitle="Review suggested matches and assign or ignore remaining columns before confirming." />
        <ColumnMappingReview key={currentJob.id + ":" + currentJob.data_type} headers={currentJob.headers} draft={draft}
          focusCategory={focusCategory} referenceHeaders={partnerAnalysis.referenceHeaders} confirmed={currentJob.mapping.confirmed} pending={mappingAction.isPending} onChange={changeMapping}
          onConfirm={() => void mappingAction.run()} onBack={() => { setFocusCategory(false); setStep(3); }} />
      </section>}
      {step === 4 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
      {step === 5 && currentJob?.data_type === "products" && <section className="step-panel wide-panel"><StepTitle number={displayNumber(5)} title="Configure units of measure" subtitle="Match each spreadsheet UOM with an existing Odoo unit or configure a new unit explicitly." />{!uomData ? (uomLoadError?.jobId === currentJob.id ? <div><ErrorBanner>{uomLoadError.message}</ErrorBanner><Button variant="secondary" onClick={() => { setUomLoadError(null); setUomRetry(value => value + 1); }}>Retry UOM loading</Button></div> : <LoadingOverlay label="Loading UOMs and suggestions" />) : uomData.mappings.length === 0 ? <><EmptyState icon="◌" title="No UOM values detected" detail="No spreadsheet column is currently mapped to uom_id or uom_po_id. You can continue without unit mapping." /><div className="step-actions"><Button variant="secondary" onClick={() => setStep(4)}>← Back</Button><Button onClick={() => { markComplete(5); setStep(6); }}>Continue →</Button></div></> : <><div className="notice info"><span>i</span><div><strong>Dynamic Odoo catalog</strong><p>{uoms.length} existing units loaded directly from Odoo. Choose an explicit action for each Excel value.</p></div></div><div className="uom-list">{uomData.mappings.map(entry => { const draft = uomDraft[entry.excel_value] ?? entry; return <div className="uom-card" key={entry.excel_value}><div className="uom-card-head"><div><strong>{entry.excel_value}</strong><small>{entry.row_count} spreadsheet rows use this unit</small><small className="uom-suggestion">Suggested: {entry.target_uom_name ?? entry.new_uom_name ?? entry.suggestion_reason ?? "No existing match suggested"}</small></div><StatusBadge status={draft.status} /></div><div className="action-choices"><label className={draft.action === "use_existing" ? "chosen" : ""}><input type="radio" name={`uom-${entry.excel_value}`} checked={draft.action === "use_existing"} onChange={() => changeUom(entry.excel_value, { action: "use_existing", status: "needs_configuration" })} />A. Use existing</label><label className={draft.action === "create_new" ? "chosen" : ""}><input type="radio" name={`uom-${entry.excel_value}`} checked={draft.action === "create_new"} onChange={() => changeUom(entry.excel_value, { action: "create_new", status: "needs_configuration" })} />B. Create new</label><label className={draft.action === "reject" ? "chosen danger-choice" : ""}><input type="radio" name={`uom-${entry.excel_value}`} checked={draft.action === "reject"} onChange={() => changeUom(entry.excel_value, { action: "reject", status: "rejected" })} />C. Reject value</label></div>{draft.action === "use_existing" ? <div className="inline-fields"><div className="form-field"><label>ODOO UNIT</label><select value={draft.target_uom_id ?? ""} onChange={event => changeUom(entry.excel_value, { target_uom_id: event.target.value ? Number(event.target.value) : null, target_uom_name: uoms.find(item => item.id === Number(event.target.value))?.name ?? null })}><option value="">Select existing unit…</option>{uoms.map(unit => <option key={unit.id} value={unit.id}>{unit.name} · ID {unit.id}{unit.uom_category ? ` · ${unit.uom_category}` : ""}</option>)}</select></div></div> : draft.action === "create_new" ? <div className="inline-fields create-fields"><div className="form-field"><label>NEW UOM NAME</label><input value={draft.new_uom_name ?? ""} onChange={event => changeUom(entry.excel_value, { new_uom_name: event.target.value })} placeholder="e.g. Pack of 6" /></div><div className="form-field"><label>UOM CATEGORY</label><input list="uom-categories" value={draft.uom_category ?? ""} onChange={event => changeUom(entry.excel_value, { uom_category: event.target.value })} placeholder="Enter category" /><datalist id="uom-categories">{Array.from(new Set(uoms.map(unit => unit.uom_category).filter((name): name is string => Boolean(name)))).map(name => <option key={name}>{name}</option>)}</datalist></div><div className="form-field"><label>REFERENCE UOM</label><select value={draft.relative_uom_id ?? ""} onChange={event => changeUom(entry.excel_value, { relative_uom_id: event.target.value ? Number(event.target.value) : null })}><option value="">Select base unit…</option>{uoms.map(unit => <option key={unit.id} value={unit.id}>{unit.name} · ID {unit.id}</option>)}</select></div><div className="form-field"><label>CONVERSION FACTOR</label><input type="number" min="0.000001" step="any" value={draft.relative_factor ?? ""} onChange={event => changeUom(entry.excel_value, { relative_factor: event.target.value ? Number(event.target.value) : null })} placeholder="Positive factor" /></div></div> : <div className="reject-warning">⚠ Rows containing “{entry.excel_value}” will be rejected or skipped during import.</div>}</div>; })}</div><label className="checkbox-card"><input type="checkbox" checked={allowCreateUoms} onChange={event => setAllowCreateUoms(event.target.checked)} /><span><strong>Allow creation of approved new units in Odoo</strong><small>New records are created only after you check this box and save these mappings.</small></span></label><div className="step-actions"><Button variant="secondary" onClick={() => setStep(4)}>← Back</Button><Button disabled={uomAction.isPending || !uomDraftValid(uomData.mappings, uomDraft) || (uomData.mappings.some(item => (uomDraft[item.excel_value] ?? item).action === "create_new") && !allowCreateUoms)} onClick={() => void uomAction.run()}>{uomAction.isPending ? "Saving mappings…" : "Confirm UOM mappings →"}</Button></div></>}</section>}
      {step === 5 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
      {step === 6 && currentJob?.data_type === "products" && <section className="step-panel wide-panel"><StepTitle number={displayNumber(6)} title="Map product categories" subtitle="Match spreadsheet categories to the live category tree in your Odoo company." />{!categories ? (categoryLoadError?.jobId === currentJob.id ? <div><ErrorBanner>{categoryLoadError.message}</ErrorBanner><Button variant="secondary" onClick={() => { setCategoryLoadError(null); setCategoryRetry(value => value + 1); }}>Retry category loading</Button></div> : <LoadingOverlay label="Loading Odoo categories and suggestions" />) : categories.mappings.length === 0 ? <><EmptyState icon="⌑" title="No category values detected" detail="No spreadsheet column is mapped to categ_id. Continue without category mapping." /><div className="step-actions"><Button variant="secondary" onClick={() => setStep(5)}>← Back</Button><Button onClick={() => { markComplete(6); setStep(7); }}>Continue →</Button></div></> : <><div className="notice info"><span>i</span><div><strong>Category values are job-specific</strong><p>{categories.odoo_categories.length} Odoo categories available for company #{currentJob.company_id}.</p></div></div><div className="mapping-table category-table"><div className="mapping-head"><span>EXCEL CATEGORY</span><span>ROW COUNT</span><span>ODOO CATEGORY / ACTION</span></div>{categories.mappings.map(entry => { const draft = categoryDraft[entry.excel_value] ?? entry; return <div className="mapping-row" key={entry.excel_value}><div><strong>{entry.excel_value}</strong><small>{draft.status.replaceAll("_", " ")}</small></div><span className="row-count">{entry.row_count}</span><div className="category-actions"><select value={draft.action === "reject" ? "reject" : draft.target_category_id ?? ""} onChange={event => event.target.value === "reject" ? changeCategory(entry.excel_value, { action: "reject", target_category_id: null }) : changeCategory(entry.excel_value, { action: "use_existing", target_category_id: Number(event.target.value), target_category_name: categories.odoo_categories.find(category => category.id === Number(event.target.value))?.name, target_complete_name: categories.odoo_categories.find(category => category.id === Number(event.target.value))?.complete_name })}><option value="">Choose category…</option>{categories.odoo_categories.map(category => <option key={category.id} value={category.id}>{category.complete_name} · ID {category.id}</option>)}<option value="reject">Reject unmatched source value</option></select></div></div>; })}</div>{Object.values(categoryDraft).some(item => item.action === "reject") && <div className="notice warning"><span>!</span><div><strong>Rejected categories affect their rows</strong><p>Rows with a rejected category can be skipped or fail validation.</p></div></div>}<div className="step-actions"><Button variant="secondary" onClick={() => setStep(5)}>← Back</Button><Button disabled={categoryAction.isPending || !categoryDraftValid(categories.mappings, categoryDraft)} onClick={() => void categoryAction.run()}>{categoryAction.isPending ? "Saving…" : "Confirm categories →"}</Button></div></>}</section>}
      {step === 6 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
      {step === 7 && currentJob && <section className="step-panel wide-panel"><StepTitle tour="validation" number={displayNumber(7)} title={isContacts ? "Validate contact data" : "Validate product data"} subtitle="Check required fields and verify records against the selected Odoo company." />{isContacts && partnerAnalysis.mixed && <PartnerWorkflowGuidance />}
        {tagBlocker && <TagBlockerCallout onBack={() => { setFocusCategory(true); setStep(4); }} />}
        <div className="validation-intro"><div className="validation-shield">✓</div><div><strong>Ready to validate</strong><p>Validation checks mapped data and Odoo references. Row-level issues can still be reviewed and partial imports can continue to a dry run.</p></div></div><ValidationActions pending={validateAction.isPending} ready={mappingReady} validated={Boolean(validation)}
          onBack={() => setStep(isContacts ? 4 : 6)} onValidate={() => void validateAction.run()} />{validation && <><div className="summary-cards"><Summary label="TOTAL ROWS" value={validation.total_rows} accent="purple" /><Summary label="VALID ROWS" value={validation.valid_rows} accent="green" /><Summary label="ERROR ROWS" value={validation.error_rows} accent="red" /><Summary label="WARNING ROWS" value={validation.warning_rows} accent="amber" /></div><div className="table-toolbar"><div><h3>Validation issues</h3><p>{validation.error_count} errors · {validation.warning_count} warnings</p></div><select value={issueFilter} onChange={event => { setIssueFilter(event.target.value as typeof issueFilter); setIssuePage(0); }}><option value="all">All issues</option><option value="error">Errors only</option><option value="warning">Warnings only</option></select></div>{issueRows.length ? <div className="table-shell"><table><thead><tr><th>ROW</th><th>{isContacts ? "REFERENCE / MATCHING KEY" : "SKU"}</th><th>FIELD</th><th>SEVERITY</th><th>MESSAGE</th></tr></thead><tbody>{visibleIssues.map((issue, index) => <tr key={`${issue.row_number}-${issue.field}-${issuePage}-${index}`}><td>#{issue.row_number}</td><td>{issue.sku ?? "—"}</td><td><code>{issue.field}</code></td><td><span className={`severity ${issue.severity}`}>{issue.severity}</span></td><td>{issue.message}</td></tr>)}</tbody></table>{issueRows.length > detailPageSize && <MiniPagination page={issuePage} pageCount={issuePageCount} onChange={setIssuePage} />}</div> : <div className="success-strip">✓ No issues found for the current validation.</div>}<ValidationFooter contacts={isContacts} hasErrors={validation.error_rows > 0}
          disabled={validateAction.isPending || !["validated", "validation_failed", "dry_run_completed"].includes(currentJob.status)}
          onContinue={() => { markComplete(7); setStep(8); }} /></>}</section>}
      {step === 7 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
      {step === 8 && currentJob && <section className="step-panel wide-panel"><StepTitle tour="dryrun" number={displayNumber(8)} title="Preview the import" subtitle="The dry run reads Odoo records and classifies changes without writing anything." />{!dryRun ? <><div className="dryrun-callout"><span className="dryrun-icon">◉</span><div><strong>Read-only preview</strong><p>No records are created or updated during this step. Review every proposed action before continuing.</p></div></div><div className="step-actions"><Button variant="secondary" onClick={() => setStep(7)}>← Back</Button><Button disabled={dryRunAction.isPending || !["validated", "validation_failed", "dry_run_completed"].includes(currentJob.status)} tip="Preview proposed creates, updates and skipped rows without writing to Odoo." onClick={() => void dryRunAction.run()}>{dryRunAction.isPending ? "Checking Odoo records…" : "Run dry run →"}</Button></div></> : <><div className="summary-cards four"><Summary label="TOTAL RECORDS" value={dryRun.total_rows} accent="purple" /><Summary label="CREATE" value={dryRun.create_count} accent="green" /><Summary label="UPDATE" value={dryRun.update_count} accent="blue" /><Summary label="SKIP" value={dryRun.skip_count} accent="red" /><Summary label="WARNING" value={dryRun.warning_count} accent="amber" /><Summary label="ERROR" value={dryRun.error_count} accent="red" /></div><div className="table-toolbar"><div><h3>Row-by-row preview</h3><p>{dryRun.total_rows} records classified · {dryRun.error_count} row-level errors{dryRun.items.length < dryRun.total_rows ? " · Only session-retained rows are available after refresh; refresh the dry run to fetch the full preview" : ""}</p></div><Button variant="secondary" tip="Preview proposed creates, updates and skipped rows without writing to Odoo." onClick={() => void dryRunAction.run()}>↻ Refresh preview</Button></div><div className="table-shell dryrun-table"><table><thead><tr><th>ROW</th>{isContacts ? <><th>CONTACT</th><th>REFERENCE</th></> : <th>PRODUCT / SKU</th>}<th>ACTION</th><th>{isContacts ? "MATCHED ODOO CONTACT" : "MATCHED ODOO PRODUCT"}</th><th>REASON &amp; WARNINGS</th><th>FIELDS TO APPLY</th></tr></thead><tbody>{visibleDryRunItems.map(item => <tr key={item.row_number}><td>#{item.row_number}</td>{isContacts ? <><td><strong>{item.product_name ?? "—"}</strong></td><td>{item.sku ?? "—"}<small className="table-sub">Matching key</small></td></> : <td><strong>{item.product_name ?? "—"}</strong><small className="table-sub">{item.sku ?? "No SKU"}</small></td>}<td><ActionBadge action={item.action} /></td><td>{item.matched_odoo_name ? <>{item.matched_odoo_name}<small className="table-sub">ID {item.matched_odoo_id}</small></> : "—"}</td><td>{item.reason}{item.warnings.length > 0 && <small className="table-warning">⚠ {item.warnings.join(" · ")}</small>}</td><td><details><summary>{Object.keys(item.fields_to_apply).length} fields</summary><pre>{JSON.stringify(item.fields_to_apply, null, 2)}</pre></details></td></tr>)}</tbody></table>{dryRun.items.length > detailPageSize && <MiniPagination page={dryRunPage} pageCount={dryRunPageCount} onChange={setDryRunPage} />}</div><div className="step-actions"><Button variant="secondary" onClick={() => { setSavedDryRun(null); setStep(7); }}>← Back</Button><Button onClick={() => { markComplete(8); setStep(9); }}>Review final confirmation →</Button></div>{dryRun.skip_count > 0 && <div className="notice warning"><span>!</span><div><strong>{dryRun.skip_count} row(s) will be skipped</strong><p>{dryRun.error_count > 0 ? `${dryRun.error_count} row(s) contain row-level errors. ` : ""}Skipped and error rows do not block the backend from importing eligible rows after job prerequisites pass. Review the rows above before continuing.</p></div></div>}</>}</section>}
      {step === 8 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
      {step === 9 && currentJob && <section className="step-panel"><StepTitle tour="confirm" number={displayNumber(9)} title="Confirm live import" subtitle={isContacts ? "Confirm to write eligible partner records to Odoo 19." : "Confirm to write eligible spreadsheet rows into Odoo 19 Inventory for the selected company."} />{isFinished ? <div className="notice info"><span>i</span><div><strong>This import is already finished</strong><p>Current status: {currentJob.status}. Repeat execution is disabled.</p><Button onClick={() => setStep(10)}>View import results and Error CSV →</Button></div></div> : <><div className="live-warning"><div className="warning-symbol">!</div><div><strong>This action modifies live Odoo {isContacts ? "partner" : "product"} records</strong><p>Creating or updating records cannot be undone from this utility. Only proceed after reviewing the dry-run results.</p></div></div><div className="confirmation-details"><div><small>DESTINATION COMPANY</small><strong>{companies.find(company => company.id === currentJob.company_id)?.name ?? `Company #${currentJob.company_id}`}</strong></div><div><small>IMPORT FILE</small><strong>{currentJob.filename}</strong></div></div>{dryRun && <div className="summary-cards four confirmation-counts"><Summary label="TOTAL RECORDS" value={dryRun.total_rows} accent="purple" /><Summary label="CREATE" value={dryRun.create_count} accent="green" /><Summary label="UPDATE" value={dryRun.update_count} accent="blue" /><Summary label="SKIP" value={dryRun.skip_count} accent="red" /><Summary label="WARNING" value={dryRun.warning_count} accent="amber" /></div>}{runConflictMessage && <div className="notice warning"><span>!</span><div><strong>Run request needs review</strong><p>{runConflictMessage}</p><Button variant="secondary" disabled={refreshConflictAction.isPending} tip="Reload the current job status from the backend." onClick={() => void refreshConflictAction.run()}>{refreshConflictAction.isPending ? "Refreshing status…" : "Refresh job status"}</Button></div></div>}{isContacts && <div className="notice warning"><span>!</span><div><strong>Review role changes</strong><p>A populated partner_role overrides the default. The Contact role can reset writable customer and vendor ranks on matched records.</p></div></div>}
        <div className="step-actions"><Button variant="secondary" onClick={() => setStep(8)}>← Back to dry run</Button><Button variant="danger" disabled={Boolean(runPrerequisiteReason) || runAction.isPending || !["products", "contacts"].includes(currentJob.data_type)} tip="Review and approve writing eligible records to live Odoo." onClick={() => setShowConfirm(true)}>Run import on Odoo →</Button></div>{runPrerequisiteReason && <div className="notice warning"><span>!</span><div><strong>Import prerequisite not met</strong><p>{runPrerequisiteReason}</p></div></div>}</>}</section>}
      {step === 9 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
      {step === 10 && currentJob && <section className="step-panel wide-panel"><StepTitle tour="results" number={displayNumber(10)} title="Import results" subtitle="Your job has finished. Review the outcome and download the error report if needed." />
        {isContacts && (() => {
          const parent = csvRecoveryJobId === currentJob.id || hasMissingParentMessage([
            ...((report?.skipped_rows ?? []).map(row => row.message)),
            ...((report?.failures ?? []).map(row => row.message)),
            ...((report?.warnings ?? []).map(row => row.message)),
            ...currentJob.validation.issues.map(issue => issue.message), currentJob.error_message ?? "",
          ]);
          return (parent || tagRecovery) && <ParentRecoveryNotice parent={parent} tags={tagRecovery} />;
        })()}{runConflictMessage && <div className="notice info"><span>i</span><div><strong>Job status refreshed</strong><p>{runConflictMessage}</p></div></div>}<div className={`result-hero ${report?.status ?? currentJob.status}`}><div className="result-emblem">{report?.status === "completed" ? "✓" : report?.status === "failed" ? "!" : "◒"}</div><div><div className="eyebrow">JOB {currentJob.id.slice(0, 8).toUpperCase()}</div><h2>{report?.status === "completed" ? "Import completed" : report?.status === "failed" ? "Import failed" : "Import finished with exceptions"}</h2><p>{currentJob.filename} · Company #{currentJob.company_id}</p></div><StatusBadge status={report?.status ?? currentJob.status} /></div><div className="summary-cards four result-counts"><Summary label="CREATED" value={report?.created_count ?? currentJob.created_count ?? 0} accent="green" /><Summary label="UPDATED" value={report?.updated_count ?? currentJob.updated_count ?? 0} accent="blue" /><Summary label="SKIPPED" value={report?.skipped_count ?? currentJob.skipped_count ?? 0} accent="amber" /><Summary label="FAILED" value={report?.failed_count ?? currentJob.failed_count ?? 0} accent="red" /></div>{!isContacts && report?.stored_products?.length ? <section className="result-messages"><h3>Stored in Odoo Inventory</h3><p>These rows were confirmed by the Odoo write response. IDs are <code>product.template</code> record IDs.</p><div className="table-shell"><table><thead><tr><th>ROW</th><th>PRODUCT</th><th>SKU</th><th>ACTION</th><th>ODOO TEMPLATE ID</th></tr></thead><tbody>{(report.stored_products ?? []).map(item => <tr key={`${item.row_number}-${item.product_tmpl_id}`}><td>#{item.row_number}</td><td>{item.product_name}</td><td><code>{item.sku}</code></td><td><ActionBadge action={item.action === "created" ? "CREATE" : "UPDATE"} /></td><td><code>{item.product_tmpl_id}</code></td></tr>)}</tbody></table></div></section> : !isContacts && report && (report.created_count + report.updated_count > 0) ? <div className="notice info"><span>i</span><div><strong>Product record IDs were not included in this response</strong><p>The report has successful write counts. Search Odoo Inventory by the SKU shown in the import file.</p></div></div> : !isContacts && report ? <div className="notice info"><span>i</span><div><strong>No successful product writes in this run</strong><p>Review skipped and failed rows in the Error CSV.</p></div></div> : null}{report?.warnings.length ? <div className="result-messages"><h3>Warnings</h3>{report.warnings.map((item, index) => <div key={index} className="message-row">Row {item.row_number} · {item.field}: {item.message}</div>)}</div> : null}{report?.skipped_rows.length ? <div className="result-messages"><h3>Skipped rows</h3>{report.skipped_rows.map((item, index) => <div key={index} className="message-row">Row {item.row_number} · {item.field}: {item.message}</div>)}</div> : null}{report?.failures.length ? <div className="result-messages"><h3>Errors</h3>{report.failures.map((item, index) => <div key={index} className="message-row danger-message">Row {item.row_number} · {item.field}: {item.message}</div>)}</div> : null}{currentJob.error_message && <div className="notice danger"><span>!</span><div><strong>Job error</strong><p>{currentJob.error_message}</p></div></div>}{!savedReport || savedReport.job_id !== currentJob.id ? <div className="notice info"><span>i</span><div><strong>Loaded from job details</strong><p>This job has no saved final run report available. Detailed run data may be unavailable after reopening a job. Download the error CSV for failed and skipped rows.</p></div></div> : null}<div className="result-actions"><Button variant="secondary" disabled={downloadAction.isPending} tip="Download the CSV report of failed or skipped rows." onClick={() => void downloadAction.run()}>{downloadAction.isPending ? "Preparing CSV…" : "↓ Download Error CSV"}</Button><Button variant="secondary" onClick={() => navigate("/history")}>View import history →</Button><Button onClick={() => { clearWizard(); setSavedReport(null); setSavedDryRun(null); setValidationEdit(null); setMappingEdit(null); setFile(null); navigate("/import"); }}>＋ Start new import</Button></div></section>}
      {step === 10 && !currentJob && <MissingJob onUpload={() => setStep(2)} />}
    </section>
    {tourOpen && <ImportTour onClose={closeTour} />}
    {showConfirm && <div className="modal-backdrop" role="presentation"><div className="confirm-modal" role="dialog" aria-modal="true" aria-labelledby="confirm-title"><div className="modal-warning">!</div><h2 id="confirm-title">Run this import on Odoo?</h2><p>This will create or update eligible {isContacts ? "partner" : "product"} records for <strong>{companies.find(company => company.id === currentJob?.company_id)?.name ?? "the selected company"}</strong>. This action cannot be reversed here.</p><div className="modal-summary">{dryRun?.create_count ?? 0} creates <span>·</span> {dryRun?.update_count ?? 0} updates <span>·</span> {dryRun?.skip_count ?? 0} skips</div><div className="modal-actions"><Button variant="secondary" disabled={runAction.isPending} onClick={() => setShowConfirm(false)}>Cancel</Button><Button variant="danger" disabled={runAction.isPending} onClick={() => void runAction.run()}>{runAction.isPending ? "Importing…" : "Confirm and run"}</Button></div></div></div>}
  </div>;
}

function StepTitle({ number, title, subtitle, tour }: { number: string; title: string; subtitle: string; tour?: string }) { return <div className="step-title" data-tour={tour}><span>{number}</span><div><h2>{title}</h2><p>{subtitle}</p></div></div>; }
function MiniPagination({ page, pageCount, onChange }: { page: number; pageCount: number; onChange: (page: number) => void }) { return <div className="mini-pagination"><span>Page {page + 1} of {pageCount}</span><div><Button variant="secondary" disabled={page <= 0} onClick={() => onChange(page - 1)}>← Previous</Button><Button variant="secondary" disabled={page + 1 >= pageCount} onClick={() => onChange(page + 1)}>Next →</Button></div></div>; }
function MissingJob({ onUpload }: { onUpload: () => void }) { return <div className="step-panel"><EmptyState icon="↗" title="No active import job" detail="Upload a spreadsheet to create a job before opening this step." action={<Button onClick={onUpload}>Go to upload</Button>} /></div>; }
function Summary({ label, value, accent }: { label: string; value: number; accent: string }) { return <div className={`summary-card ${accent}`}><small>{label}</small><strong>{value.toLocaleString()}</strong><i /></div>; }
function ActionBadge({ action }: { action: string }) { return <span className={`action-badge ${action.toLowerCase()}`}>{action}</span>; }
function formatBytes(bytes: number) { if (bytes < 1024) return `${bytes} B`; if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`; return `${(bytes / (1024 * 1024)).toFixed(2)} MB`; }
function uomDraftValid(items: UomMappingEntry[], draft: Record<string, UomMappingEntry>) { return items.every(item => { const row = draft[item.excel_value] ?? item; return row.action === "reject" || (row.action === "use_existing" ? Boolean(row.target_uom_id) : Boolean(row.new_uom_name?.trim() && row.uom_category?.trim() && row.relative_uom_id && row.relative_factor && row.relative_factor > 0)); }); }
function categoryDraftValid(items: CategoryMappingEntry[], draft: Record<string, CategoryMappingEntry>) { return items.every(item => { const row = draft[item.excel_value] ?? item; return row.action === "reject" || Boolean(row.target_category_id); }); }
