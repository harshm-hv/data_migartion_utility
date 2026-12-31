import { Tooltip } from "./Tooltip";
import { Button } from "./AppShell";

export function ValidationBadge({ outcome }: { outcome: "pass" | "fail" | null }) {
  if (!outcome) return null;
  return <Tooltip text={outcome === "pass" ? "No blocking validation errors were found." : "Blocking errors or skipped rows need review."} focusable><span role="status" className={`badge ${outcome === "pass" ? "success" : "danger"}`}>
    <i />{outcome === "pass" ? "Validation successful" : "Validation failed"}
  </span></Tooltip>;
}

export function TagBlockerCallout({ onBack }: { onBack: () => void }) {
  return <aside className="notice warning tag-blocker" role="note"><span>!</span><div>
    <strong>Missing Tags / Category</strong>
    <p>Unmap Tags / Category to import contacts now, or create missing tags in Odoo first.</p>
    <Button variant="secondary" tip="Return to mapping to review or unmap Tags." onClick={onBack}>Back to Field mapping</Button>
  </div></aside>;
}
