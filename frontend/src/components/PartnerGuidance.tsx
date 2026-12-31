import { Button } from "./AppShell";
import { downloadContactsTemplate } from "../utils/partnerGuidance";

export function ContactsTemplate() {
  return <div className="partner-guidance">
    <Button variant="secondary" tip="Download a CSV with Contacts headers and example rows." onClick={downloadContactsTemplate}>Download Contacts Template (CSV)</Button>
    <p>Includes example companies and a child contact. Use the company name in <code>parent_name</code>.</p>
    <p>Tag values must match exact existing Odoo tag names. Keeping <code>category_id</code> unmapped is safest when unsure.</p>
    <p>Review or avoid <code>mobile</code>, <code>external_id</code>, <code>state_code</code> and <code>country_code</code>. Mobile and external IDs are not separate import fields. State and country values need valid Odoo matches.</p>
  </div>;
}

export function PartnerWorkflowGuidance() {
  return <aside className="notice info partner-guidance" role="note"><span>i</span><div>
    <strong>One upload, two passes</strong>
    <p>One <code>.xlsx</code> or <code>.csv</code> file can contain companies and contacts. Pass 1 creates or updates companies. Pass 2 links child contacts using <code>parent_name</code>.</p>
  </div></aside>;
}

export function ParentRecoveryNotice({ parent = true, tags = false }: { parent?: boolean; tags?: boolean }) {
  return <div className="notice warning" role="note"><span>!</span><div>
    {parent && <div>Re-run child rows with <code>parent_ref</code> unmapped, or link them inside Odoo's Contacts tab.</div>}
    {tags && <div>If rows failed only due to missing tags, re-run with Tags unmapped (or strip/clean tag values in your sheet).</div>}
  </div></div>;
}
