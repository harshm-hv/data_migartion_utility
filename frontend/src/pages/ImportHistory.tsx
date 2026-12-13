import { useEffect, useState } from "react";
import { getImportHistory, getImportJob } from "../api/imports";
import { Button, EmptyState, ErrorBanner, PageHeading } from "../components/AppShell";
import { useImportWizard } from "../hooks/useImportWizard";
import type { ImportHistoryEntry } from "../types/import";
import { HistoryTable } from "./Dashboard";

export default function ImportHistory() {
  const { navigate, setJob, setReport, setStep, clearWizard } = useImportWizard();
  const [items, setItems] = useState<ImportHistoryEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loadedOffset, setLoadedOffset] = useState<number | null>(null);
  const loading = loadedOffset !== offset;
  const [error, setError] = useState("");
  const limit = 10;
  useEffect(() => {
    let active = true;
    getImportHistory({ limit, offset }).then(data => { if (active) { setItems(data.items); setTotal(data.total); setError(""); setLoadedOffset(offset); } })
      .catch(cause => { if (active) setError(cause instanceof Error ? cause.message : "Could not load import history."); })
      .finally(() => { if (active) setLoadedOffset(offset); });
    return () => { active = false; };
  }, [offset]);
  const open = async (id: string) => {
    try { const detail = await getImportJob(id); setJob(detail); setReport(detail.run_report); setStep(10); navigate("/import"); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Could not open this import."); }
  };
  return <div className="content-wrap">
    <PageHeading eyebrow="WORKSPACE / ACTIVITY" title="Import history" subtitle="Review previous spreadsheet jobs and their outcomes." action={<Button onClick={() => { clearWizard(); navigate("/import"); }}>＋ New import</Button>} />
    {error && <ErrorBanner>{error}</ErrorBanner>}
    <section className="section-block history-section"><div className="section-heading"><div><h2>All imports <span className="count-label">{total}</span></h2><p>Newest jobs appear first.</p></div><span className="quiet-pill">↻ Live job records</span></div>
      {loading ? <div className="table-placeholder">Loading history…</div> : items.length ? <HistoryTable items={items} onOpen={id => void open(id)} /> : <EmptyState icon="◷" title="Your history is empty" detail="Completed and active import jobs will appear here." action={<Button onClick={() => navigate("/import")}>Create an import</Button>} />}
      {total > limit && <div className="pagination"><span>Showing {offset + 1}–{Math.min(offset + items.length, total)} of {total}</span><div><Button variant="secondary" disabled={offset === 0 || loading} onClick={() => setOffset(Math.max(0, offset - limit))}>← Previous</Button><Button variant="secondary" disabled={offset + limit >= total || loading} onClick={() => setOffset(offset + limit)}>Next →</Button></div></div>}
    </section>
  </div>;
}
