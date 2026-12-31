import { useEffect, useRef, useState } from "react";
import { Tooltip } from "./Tooltip";
import { Button } from "./AppShell";
import { canAssignTarget, dropdownFields, sharedTargets, wireTarget, autoMapping, mappingProblems, mappingStatus, targetFields, type MappingDecision, type MappingDraft } from "../utils/fieldMapping";
import { isMobileHeader } from "../utils/partnerImport";
import { parentReferenceWarnings } from "../utils/partnerGuidance";

interface Props {
  headers: string[];
  draft: MappingDraft;
  referenceHeaders: string[];
  focusCategory?: boolean;
  confirmed: boolean;
  pending: boolean;
  onChange: (header: string, field: string | null, decision?: MappingDecision) => void;
  onConfirm: () => void;
  onBack: () => void;
}

export function ColumnMappingReview({ headers, draft, referenceHeaders, focusCategory = false, confirmed, pending, onChange, onConfirm, onBack }: Props) {
  const [filter, setFilter] = useState<"all" | "review">("all");
  const [reviewed, setReviewed] = useState(false);
  const categoryRef = useRef<HTMLSelectElement>(null);
  const categoryHeader = headers.find(header => draft.mapping[header] === "category_id")
    ?? headers.find(header => /^(tags?|categories|category_id)$/i.test(header.trim()));
  useEffect(() => {
    if (focusCategory && categoryRef.current) {
      categoryRef.current.focus({ preventScroll: true });
      categoryRef.current.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [focusCategory, categoryHeader]);
  const fields = dropdownFields(draft.dataType);
  const supportedFields = targetFields(draft.dataType);
  const auto = autoMapping(headers, draft.dataType);
  const problems = mappingProblems(headers, draft.mapping, draft.dataType);
  const blocked = !fields.length || !!(problems.missing.length || problems.invalid.length || problems.duplicateHeaders.length);
  const mobile = draft.dataType === "contacts" ? headers.filter(isMobileHeader) : [];
  const unmappedMobile = mobile.filter(header => !draft.mapping[header]);
  const parentWarnings = draft.dataType === "contacts" ? parentReferenceWarnings(draft.mapping, referenceHeaders) : [];
  const hasParentMapping = draft.dataType === "contacts" && Object.values(draft.mapping).includes("parent_id");
  const phoneTaken = headers.some(header => draft.mapping[header] === "phone");
  const shared = sharedTargets(headers, draft.mapping, draft.dataType);
  const preferredSource = (field: string, sources: string[]) => {
    const preferred = draft.preferredSources?.[field] ?? (field === "phone" ? draft.phoneSource : undefined);
    return preferred && sources.includes(preferred) ? preferred : sources[0];
  };
  const rows = headers.map((header, index) => ({
    header, index, status: mappingStatus(header, draft, auto, confirmed, problems.duplicates),
  })).filter(row => filter === "all" || row.status === "Needs review");

  const change = (header: string, field: string | null, decision?: MappingDecision) => {
    setReviewed(false);
    onChange(header, field, decision);
  };
  return <>
    <div className="mapping-summary"><span>{Object.values(draft.mapping).filter(Boolean).length} mapped columns</span>
      <span>{headers.length} spreadsheet columns</span></div>
    <div className="mapping-filter" aria-label="Column filter">
      <button type="button" aria-pressed={filter === "all"} onClick={() => setFilter("all")}>All columns</button>
      <button type="button" aria-pressed={filter === "review"} onClick={() => setFilter("review")}>Needs review only</button>
    </div>
    <div className="mapping-table">
      <div className="mapping-head"><span>SPREADSHEET COLUMN</span><span /><span>{draft.dataType === "contacts" ? "ODOO CONTACT FIELD" : "ODOO FIELD"}</span><span>STATUS</span></div>
      {rows.map(({ header, index, status }) => <div className={`mapping-row ${focusCategory && header === categoryHeader ? "mapping-row-highlight" : ""}`} key={`${header}-${index}`}>
        <div>{draft.dataType === "contacts" && mappingHint(header, draft.mapping[header])
          ? <Tooltip text={mappingHint(header, draft.mapping[header])!}><strong tabIndex={0}>{header}</strong></Tooltip>
          : <strong>{header}</strong>}</div><span className="mapping-arrow">→</span>
        <select ref={header === categoryHeader ? categoryRef : undefined} aria-label={`Odoo field for ${header}`} value={draft.mapping[header] ?? (draft.decisions[header] === "ignored" ? "__ignore" : "")}
          onChange={event => {
            const value = event.target.value;
            if (value === "__ignore") change(header, null, "ignored");
            else if (!value) change(header, null);
            else if (canAssignTarget(draft.dataType, value)) change(header, value, "manual");
          }}>
          <option value="">Needs review — do not import</option>
          <option value="__ignore">Do not import this column</option>
          {fields.map(field => {
            const target = wireTarget(draft.dataType, field);
            const alreadyMapped = headers.some(other => other !== header && draft.mapping[other]
              && wireTarget(draft.dataType, draft.mapping[other]!) === target);
            return <option key={field} value={field}>{field}{target !== field ? ` · maps to ${target}` : ""}{problems.missing.includes(target) ? " · required" : ""}
              {alreadyMapped ? " · Shared / Already mapped" : ""}
              {!supportedFields.includes(target) ? " · API unsupported" : ""}
            </option>;
          })}
        </select>
        <span className={`mapping-status ${status.toLowerCase().replaceAll(" ", "-")}`}>{status}</span>
        {draft.mapping[header] && wireTarget(draft.dataType, draft.mapping[header]!) !== draft.mapping[header] && <small className="mapping-alias-note">
          Sends {wireTarget(draft.dataType, draft.mapping[header]!)} to the current import API.
        </small>}
        {shared.filter(([, sources]) => sources.includes(header)).map(([field, sources]) => <div className="shared-target-note" key={field}>
          <span className="mapping-status">Shared / Already mapped</span> {field} is shared by {sources.join(", ")}.
          Only {preferredSource(field, sources)} will be sent to Odoo.
        </div>)}
        {draft.dataType === "contacts" && draft.mapping[header] === "category_id" && <div className="notice warning mapping-row-warning" role="note">
          <span>!</span><div>Missing tags in Odoo will skip the entire row; unmap Tags unless all values already exist in Odoo.
            <Button variant="secondary" onClick={() => change(header, null, "ignored")}>Skip / Unmap</Button></div>
        </div>}
      </div>)}
      {!rows.length && <p className="mapping-empty">No columns need review.</p>}
    </div>
    {mobile.length > 0 && <div className="notice warning" role="note"><span>!</span><div>
      <strong>Mobile columns need review</strong>
      <p>Odoo 19 <code>res.partner</code> has no separate <code>mobile</code> field. Map it to <code>phone</code> manually or rename the column to phone if appropriate.
        {phoneTaken && !!unmappedMobile.length && " Selecting phone for mobile will use mobile as the phone source."}</p>
      {unmappedMobile.length === 1 && <Button variant="secondary" onClick={() => change(unmappedMobile[0], "phone", "manual")}>Map {unmappedMobile[0]} to phone</Button>}
    </div></div>}
    {parentWarnings.length > 0 && <div className="notice warning" role="note"><span>!</span><div>
      <strong>Review parent company mapping</strong>
      <p>Current backend matches parent companies by Name, not Reference. Use a company-name column (e.g., <code>parent_name</code>) or leave unmapped to avoid skipped rows.</p>
      <small>{parentWarnings.join(", ")}</small>
    </div></div>}
    {hasParentMapping && <div className="notice info" role="note"><span>i</span><div>
      Duplicate or ambiguous <code>parent_name</code> matches in Odoo can cause an “Ambiguous parent company” lookup error.
    </div></div>}
    {blocked && <div className="notice warning" role="alert"><span>!</span><div><strong>Resolve mapping problems before continuing</strong>
      {!!problems.missing.length && <p>Required fields missing - {problems.missing.join(", ")}.</p>}

      {!!problems.invalid.length && <p>The current import API does not support {problems.invalid.join(", ")}. Choose a supported field or do not import this column.</p>}
      {!!problems.duplicateHeaders.length && <p>Duplicate spreadsheet headers must be renamed in the file - {problems.duplicateHeaders.join(", ")}.</p>}
    </div></div>}
    <label className="checkbox-card"><input type="checkbox" checked={reviewed} onChange={event => setReviewed(event.target.checked)} />
      <span><strong>I have reviewed these mappings</strong><small>Unmapped columns will not be imported.</small></span></label>
    <div className="step-actions"><Button variant="secondary" onClick={onBack}>← Back</Button>
      <Button disabled={pending || blocked || !reviewed} onClick={onConfirm}>{pending ? "Saving…" : "Confirm field mapping →"}</Button></div>
  </>;
}

function mappingHint(header: string, field: string | null | undefined) {
  const key = header.toLowerCase().replace(/[^a-z0-9]/g, "");
  if (field === "parent_id" || key === "parentname") return "Use the exact company name to link this contact to its parent.";
  if (field === "partner_role" || key === "partnerrole") return "A populated partner_role overrides the default Contact, Customer, Vendor or Both role.";
  if (field === "category_id" || key === "tags" || key === "categoryid") return "Missing Odoo tags skip the row. Leave Tags unmapped unless all names exist.";
  if (isMobileHeader(header)) return "Odoo has no separate mobile field. Map to phone manually if appropriate.";
  return null;
}
