import { useEffect, useState } from "react";
import { getCompanies } from "../api/companies";
import { getImportHistory, getImportJob } from "../api/imports";
import type { ImportHistoryEntry } from "../types/import";
import { useImportWizard } from "../hooks/useImportWizard";
import { Button, EmptyState, ErrorBanner, PageHeading, StatusBadge } from "../components/AppShell";

export default function Dashboard() {
  const { navigate, job, step, openJob, clearWizard } = useImportWizard();
  const [items, setItems] = useState<ImportHistoryEntry[]>([]);
  const [totalImports, setTotalImports] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [historyError, setHistoryError] = useState("");
  useEffect(() => { getImportHistory({ limit: 5, offset: 0 }).then(result => { setItems(result.items); setTotalImports(result.total); }).catch(cause => setHistoryError(cause instanceof Error ? cause.message : "Could not load dashboard history.")).finally(() => setLoading(false)); }, []);
  return <div className="content-wrap">
    <PageHeading eyebrow="OVERVIEW / DATA OPERATIONS" title="Import Workspace" subtitle="Validate and track spreadsheet imports into Odoo 19 (Products, Contacts, Customers, Vendors)." action={<Button onClick={() => { clearWizard(); navigate("/import"); }}>＋ New import</Button>} />
    <section className="metric-grid">
      <Metric label="TOTAL IMPORTS" value={totalImports === null ? "—" : totalImports.toLocaleString()} foot="All import jobs" icon="↗" />
      <Metric label="ACTIVE JOB" value={job ? "1" : "0"} foot={job ? job.status.replaceAll("_", " ") : "No job in progress"} icon="◉" accent="violet" />
      <Metric label="ROWS IN ACTIVE JOB" value={job ? job.row_count.toLocaleString() : "0"} foot={job?.filename ?? "Start a new import"} icon="▤" accent="blue" />
      <Metric label="FILE FORMATS" value="2" foot=".XLSX and .CSV accepted" icon="⌁" accent="green" />
    </section>
    {job && <section className="resume-card"><div className="resume-symbol">↗</div><div className="resume-copy"><div className="eyebrow">PICK UP WHERE YOU LEFT OFF</div><strong>{job.filename}</strong><span>{job.row_count.toLocaleString()} rows · Company #{job.company_id} · Step {step} of 10</span></div><Button variant="secondary" onClick={() => navigate("/import")}>Resume import <span>→</span></Button></section>}
    <section className="section-block"><div className="section-heading"><div><h2>Recent imports</h2><p>The latest spreadsheet jobs in your workspace.</p></div><button className="text-link" onClick={() => navigate("/history")}>View history <span>→</span></button></div>
      {historyError && <ErrorBanner>{historyError}</ErrorBanner>}
      {loading ? <div className="table-placeholder">Loading imports…</div> : !historyError && items.length ? <HistoryTable items={items} onOpen={async id => { try { const detail = await getImportJob(id); openJob(detail); navigate("/import"); } catch (cause) { setHistoryError(cause instanceof Error ? cause.message : "Could not open this import."); } }} /> : !historyError && <EmptyState icon="▤" title="No imports yet" detail="Create your first import to see activity here." action={<Button onClick={() => { clearWizard(); navigate("/import"); }}>Start an import</Button>} />}
    </section>
    <div className="footer-note"><span>✦</span> Data stays in your environment. No credentials are stored in this frontend.</div>
  </div>;
}

function Metric({ label, value, foot, icon, accent = "purple" }: { label: string; value: string; foot: string; icon: string; accent?: string }) {
  return <div className="metric-card"><div className="metric-top"><span>{label}</span><span className={`metric-icon ${accent}`}>{icon}</span></div><strong>{value}</strong><small>{foot}</small></div>;
}


const modelLabels: Record<string, string> = {
  products: "Products", product: "Products", "product.template": "Products",
  contacts: "Contacts / Partners", customers: "Customers", vendors: "Vendors",
  "res.partner": "Contacts / Partners",
};

const dateFormatter = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit", month: "short", year: "numeric",
});

function formatImportDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : dateFormatter.format(date);
}

export function HistoryTable({ items, onOpen }: { items: ImportHistoryEntry[]; onOpen: (id: string) => void }) {
  const [companies, setCompanies] = useState<Record<number, string>>({});
  useEffect(() => {
    let active = true;
    getCompanies().then(result => {
      if (active) setCompanies(Object.fromEntries(result.companies.map(company => [company.id, company.name])));
    }).catch(() => { /* Use the company fallback when names are unavailable. */ });
    return () => { active = false; };
  }, []);
  return <div className="table-shell recent-table"><table>
    <thead><tr><th>FILE NAME</th><th>COMPANY</th><th>ROWS</th><th>RESULT</th><th>STATUS</th><th>UPDATED</th><th><span className="sr-only">Open</span></th></tr></thead>
    <tbody>{items.map(item => <tr key={item.id} onClick={() => onOpen(item.id)}>
      <td><span className="file-mini" aria-hidden="true">▤</span><span className="file-cell"><strong>{item.filename}</strong><small className="model-pill">{modelLabels[item.data_type.toLowerCase()] ?? item.data_type.replaceAll("_", " ")}</small></span></td>
      <td>{companies[item.company_id] || "My Company"}</td>
      <td className="numeric">{item.total_rows.toLocaleString()}</td>
      <td className="numeric"><span className="result-count">{item.created_count.toLocaleString()} created</span><span className="result-muted"> · {item.updated_count.toLocaleString()} updated</span></td>
      <td><StatusBadge status={item.status} /></td>
      <td className="date-cell">{formatImportDate(item.updated_at)}</td>
      <td><button className="row-arrow" aria-label={`Open import ${item.filename}`} onClick={event => { event.stopPropagation(); onOpen(item.id); }}>→</button></td>
    </tr>)}</tbody>
  </table></div>;
}
