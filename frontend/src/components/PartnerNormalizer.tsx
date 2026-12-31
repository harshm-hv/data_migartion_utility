import { Button } from "./AppShell";
import type { NormalizedPartners } from "../utils/normalizePartners";

export function PartnerNormalizer({ roleLabel, available, pending, result, applied, onNormalize, onUse, onReset }: {
  roleLabel: string; available: boolean; pending: boolean; result: NormalizedPartners | null;
  applied: boolean; onNormalize: () => void; onUse: () => void; onReset: () => void;
}) {
  return <section className="normalize-panel">
    <Button variant="secondary" disabled={!available || pending} onClick={onNormalize}>
      {pending ? "Preparing normalization…" : `Auto-Normalize for ${roleLabel}`}
    </Button>
    {!available && <p>Select a spreadsheet and contact role to normalize locally.</p>}
    {result && <div className="notice info normalize-summary" role="status"><span>i</span><div>
      <strong>Normalization · Before → After</strong>
      <p>Original: {result.originalRows.length} rows → Normalized: {result.rows.length} rows. Original file preserved.</p>
      <ul>
        <li>Rows reordered: 0 → {result.counts.reordered}</li>
        <li>Booleans/roles standardized: 0 → {result.counts.standardized} rows</li>
        <li>Whitespace/phone/GSTIN cleaned: 0 → {result.counts.cleaned} rows</li>
        <li>Needs review: 0 → {result.counts.review} rows</li>
        <li>Blank roles defaulted: 0 → {result.counts.defaulted} · Role conflicts: {result.counts.conflicts}</li>
      </ul>
      {!!result.issues.length && <details><summary>Review flagged original rows</summary>
        <ul>{result.issues.map(issue => <li key={issue.row}>Row {issue.row}: {issue.message}</li>)}</ul>
      </details>}
      <p>Counts are per row. Review flagged values before importing. The normalized file contains the selected sheet.</p>
      <div className="normalize-actions">
        {!applied && <Button onClick={onUse}>Use normalized file</Button>}
        {applied && <strong>Normalized file selected</strong>}
        <Button variant="secondary" onClick={onReset}>Reset to original</Button>
      </div>
    </div></div>}
  </section>;
}
