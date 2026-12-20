import { useEffect, useState } from "react";
import { getImportHistory, getImportJob } from "../api/imports";
import type { ImportHistoryEntry } from "../types/import";
import { useImportWizard } from "../hooks/useImportWizard";
import { Button, EmptyState, ErrorBanner, PageHeading, StatusBadge } from "../components/AppShell";

export default function Dashboard() {
  const { navigate, job, setStep, step, setJob, setReport, clearWizard } = useImportWizard();
  const [items, setItems] = useState<ImportHistoryEntry[]>([]);
  const [totalImports, setTotalImports] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [historyError, setHistoryError] = useState("");
  useEffect(() => { getImportHistory({ limit: 5, offset: 0 }).then(result => { setItems(result.items); setTotalImports(result.total); }).catch(cause => setHistoryError(cause instanceof Error ? cause.message : "Could not load dashboard history.")).finally(() => setLoading(false)); }, []);
  return <div className="content-wrap">
    <PageHeading eyebrow="OVERVIEW / DATA OPERATIONS" title="Good morning, Operator" subtitle="Your product data pipeline, at a glance." action={<Button onClick={() => { clearWizard(); navigate("/import"); }}>＋ New import</Button>} />
    <section className="metric-grid">
      <Metric label="TOTAL IMPORTS" value={totalImports === null ? "—" : String(totalImports).padStart(2, "0")} foot="All import jobs" icon="↗" />
      <Metric label="ACTIVE JOB" value={job ? "01" : "00"} foot={job ? job.status.replaceAll("_", " ") : "No job in progress"} icon="◉" accent="violet" />
      <Metric label="ROWS IN ACTIVE JOB" value={job ? job.row_count.toLocaleString() : "—"} foot={job?.filename ?? "Start a new import"} icon="▤" accent="blue" />
      <Metric label="FILE FORMATS" value="2" foot=".XLSX and .CSV accepted" icon="⌁" accent="green" />
    </section>
    {job && <section className="resume-card"><div className="resume-symbol">↗</div><div className="resume-copy"><div className="eyebrow">PICK UP WHERE YOU LEFT OFF</div><strong>{job.filename}</strong><span>{job.row_count.toLocaleString()} rows · Company #{job.company_id} · Step {step} of 10</span></div><Button variant="secondary" onClick={() => navigate("/import")}>Resume import <span>→</span></Button></section>}
    <section className="section-block"><div className="section-heading"><div><h2>Recent imports</h2><p>The latest spreadsheet jobs in your workspace.</p></div><button className="text-link" onClick={() => navigate("/history")}>View history <span>→</span></button></div>
      {historyError && <ErrorBanner>{historyError}</ErrorBanner>}
      {loading ? <div className="table-placeholder">Loading imports…</div> : !historyError && items.length ? <HistoryTable items={items} onOpen={async id => { try { const detail = await getImportJob(id); setJob(detail); setReport(detail.run_report); setStep(10); navigate("/import"); } catch (cause) { setHistoryError(cause instanceof Error ? cause.message : "Could not open this import."); } }} /> : !historyError && <EmptyState icon="▤" title="No imports yet" detail="Create your first import to see activity here." action={<Button onClick={() => { clearWizard(); navigate("/import"); }}>Start an import</Button>} />}
    </section>
    <div className="footer-note"><span>✦</span> Data stays in your environment. No credentials are stored in this frontend.</div>
  </div>;
}

function Metric({ label, value, foot, icon, accent = "purple" }: { label: string; value: string; foot: string; icon: string; accent?: string }) {
  return <div className="metric-card"><div className="metric-top"><span>{label}</span><span className={`metric-icon ${accent}`}>{icon}</span></div><strong>{value}</strong><small>{foot}</small><div className={`metric-line ${accent}`} /></div>;
}

export function HistoryTable({ items, onOpen }: { items: ImportHistoryEntry[]; onOpen: (id: string) => void }) {
  return <div className="table-shell"><table><thead><tr><th>FILE NAME</th><th>COMPANY</th><th>ROWS</th><th>RESULT</th><th>STATUS</th><th>UPDATED</th><th /></tr></thead><tbody>{items.map(item => <tr key={item.id} onClick={() => onOpen(item.id)}><td><span className="file-mini">▤</span><span className="file-cell"><strong>{item.filename}</strong><small>{item.data_type}</small></span></td><td><span className="company-chip">#{item.company_id}</span></td><td>{item.total_rows.toLocaleString()}</td><td><span className="result-count">{item.created_count} created</span><span className="result-muted"> · {item.updated_count} updated</span></td><td><StatusBadge status={item.status} /></td><td className="date-cell">{new Date(item.updated_at).toLocaleDateString()}</td><td><button className="row-arrow" aria-label="Open import">→</button></td></tr>)}</tbody></table></div>;
}
