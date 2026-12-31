import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "vite";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

let server, imports, mappings, resume, partners, fields, guidance, previewFile;
before(async () => {
  server = await createServer({ configFile: false, server: { middlewareMode: true }, appType: "custom" });
  [imports, mappings, resume, partners, fields, guidance, previewFile] = await Promise.all([
    server.ssrLoadModule("/src/api/imports.ts"),
    server.ssrLoadModule("/src/api/mappings.ts"),
    server.ssrLoadModule("/src/context/jobResume.ts"),
    server.ssrLoadModule("/src/utils/partnerImport.ts"),
    server.ssrLoadModule("/src/utils/fieldMapping.ts"),
    server.ssrLoadModule("/src/utils/partnerGuidance.ts"),
    server.ssrLoadModule("/src/utils/partnerFilePreview.ts"),
  ]);
});
after(async () => { await server?.close(); });

test("Products and all Contacts roles use the existing multipart contract", async t => {
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    requests.push({ url, init });
    return Response.json({ id: "job" });
  });
  const file = new File(["name,email"], "contacts.csv", { type: "text/csv" });
  await imports.uploadSpreadsheet({ file, companyId: 1 });
  assert.equal(requests[0].init.body.get("data_type"), "products");
  assert.equal(requests[0].init.body.has("contact_role"), false);
  for (const role of ["contact", "customer", "vendor", "both"]) {
    await imports.uploadSpreadsheet({ file, companyId: 1, dataType: "contacts", contactRole: role });
    const { url, init } = requests.at(-1);
    assert.ok(url.endsWith("/imports/upload"));
    assert.equal(init.method, "POST");
    assert.equal(init.body.get("data_type"), "contacts");
    assert.equal(init.body.get("contact_role"), role);
  }
});

test("mobile suggestions stay unmapped until explicitly selected", () => {
  assert.deepEqual(partners.ROLE_OPTIONS.map(x => x.value), ["contact", "customer", "vendor", "both"]);
  assert.ok(partners.PARTNER_FIELDS.includes("name"));
  assert.ok(partners.PARTNER_FIELDS.includes("phone"));
  assert.ok(!partners.PARTNER_FIELDS.includes("mobile"));
  for (const header of ["Mobile", "Mobile Number", "mobile_no", "Cell Phone", "Cell", "Cellphone"]) {
    assert.equal(partners.isMobileHeader(header), true);
    assert.equal(partners.partnerSuggestions([header], { [header]: "phone" })[header], null);
  }
  assert.deepEqual(partners.partnerSuggestions(["Name", "Unknown"], { Name: "name" }), { Name: "name", Unknown: null });
});

test("resume routes Products and Contacts by status without permitting invalid execution", () => {
  const job = (data_type, status) => ({ id: "job", data_type, status, mapping: { confirmed: status !== "uploaded" } });
  assert.equal(resume.jobResumeState(job("products", "mapping_confirmed")).step, 5);
  assert.equal(resume.jobResumeState(job("contacts", "mapping_confirmed")).step, 7);
  assert.equal(resume.safeJobStep(job("contacts", "mapping_confirmed"), 5), 7);
  assert.equal(resume.safeJobStep(job("contacts", "mapping_confirmed"), 6), 7);
  for (const status of ["completed", "partially_completed", "completed_with_errors", "failed"]) {
    assert.equal(resume.jobResumeState(job("contacts", status)).step, 10);
  }
  assert.equal(resume.jobResumeState(job("contacts", "uploaded")).step, 3);
  assert.equal(resume.jobResumeState(job("contacts", "running")).step, 9);
  assert.equal(resume.safeJobStep(job("contacts", "uploaded"), 10), 3);
  assert.equal(resume.safeJobStep(job("contacts", "dry_run_completed"), 9), 8);
  assert.equal(resume.safeJobStep(job("contacts", "dry_run_completed"), 9, "job"), 9);
  assert.equal(resume.safeJobStep(job("contacts", "future_status"), 9, "job"), 3);
  assert.equal(resume.safeJobStep(job("future_type", "dry_run_completed"), 9, "job"), 3);
});

test("mapping, validation, dry run, execution, history and CSV reuse existing endpoints", async t => {
  const calls = [];
  const actions = ["CREATE", "UPDATE", "SKIP", "WARNING", "ERROR"];
  const preview = { create_count: 1, update_count: 1, skip_count: 1, warning_count: 1, error_count: 1,
    items: actions.map((action, i) => ({ action, row_number: i + 1, reason: action, warnings: [] })) };
  t.mock.method(globalThis, "fetch", async (url, init = {}) => {
    const path = new URL(url).pathname;
    calls.push({ path, method: init.method ?? "GET", body: init.body });
    if (path.endsWith("/errors.csv")) return new Response("row_number,status\n2,failed", {
      headers: { "Content-Type": "text/csv" },
    });
    if (path.endsWith("/dry-run")) return Response.json(preview);
    return Response.json({ id: "job", status: "completed", created_count: 1, updated_count: 1,
      skipped_count: 1, failed_count: 1, failures: [], skipped_rows: [], warnings: [] });
  });
  const originalDocument = globalThis.document;
  let clicked = false;
  globalThis.document = {
    createElement: () => ({ click: () => { clicked = true; }, remove() {} }),
    body: { appendChild() {} },
  };
  try {
    await mappings.updateColumnMapping("job", { mapping: { Name: "name", Mobile: null } });
    await imports.validateImportJob("job");
    const dryRun = await imports.dryRunImportJob("job");
    assert.deepEqual(dryRun.items.map(x => x.action), actions);
    assert.equal(dryRun.error_count, 1);
    const report = await imports.runImportJob("job");
    assert.equal(report.stored_products, undefined);
    const detail = await imports.getImportJob("job");
    assert.equal(detail.run_report, undefined);
    await imports.getImportHistory();
    await imports.downloadImportErrorsCsv("job");
    assert.equal(clicked, true);
    assert.deepEqual(calls.map(x => [x.method, x.path]), [
      ["PUT", "/imports/job/mapping"], ["POST", "/imports/job/validate"],
      ["POST", "/imports/job/dry-run"], ["POST", "/imports/job/run"],
      ["GET", "/imports/job"], ["GET", "/imports"], ["GET", "/imports/job/errors.csv"],
    ]);
    assert.deepEqual(JSON.parse(calls[3].body), { confirm: true });
  } finally {
    if (originalDocument === undefined) delete globalThis.document;
    else globalThis.document = originalDocument;
  }
});

test("partner workbook headers map conservatively without product fields or duplicate targets", () => {
  // Header row from Odoo19_Partners_Import_Test.xlsx, Partners_Import_Data.
  const headers = ["external_id", "ref", "name", "company_type", "parent_ref", "type", "email", "phone",
    "street", "street2", "city", "state_code", "zip", "country_code", "vat", "customer_rank",
    "supplier_rank", "tags", "company_name"];
  const mapping = fields.autoMapping(headers, "contacts");
  for (const header of ["external_id", "type", "customer_rank", "supplier_rank", "company_name"]) assert.equal(mapping[header], null);
  for (const header of ["ref", "name", "company_type", "email", "phone", "street", "street2", "city", "zip", "vat"]) assert.equal(mapping[header], header);
  assert.equal(mapping.parent_ref, null);
  assert.equal(mapping.state_code, "state_id");
  assert.equal(mapping.country_code, "country_id");
  assert.equal(mapping.tags, null);
  assert.deepEqual(fields.mappingProblems(headers, mapping, "contacts"), { missing: [], duplicates: [], invalid: [], duplicateHeaders: [] });
  for (const field of ["standard_price", "default_code", "type"]) assert.ok(!fields.targetFields("contacts").includes(field));
});

test("ambiguous matches and mobile stay in review; manual assignments remain one-to-one", () => {
  const headers = ["Name", "VAT", "GSTIN", "Mobile", "Cell Phone", "Phone", "custom"];
  const mapping = fields.autoMapping(headers, "contacts");
  assert.equal(mapping.Name, "name");
  for (const header of ["VAT", "GSTIN", "Mobile", "Cell Phone", "custom"]) assert.equal(mapping[header], null);
  assert.equal(mapping.Phone, "phone");
  const draft = { jobId: "job", dataType: "contacts", mapping, decisions: {} };
  assert.equal(fields.mappingStatus("Name", draft, mapping, false, []), "Auto-matched");
  assert.equal(fields.mappingStatus("Mobile", draft, mapping, false, []), "Needs review");
  const manual = { ...draft, mapping: { ...mapping, Phone: null, Mobile: "phone" }, decisions: { Mobile: "manual", Phone: "ignored" } };
  assert.equal(fields.mappingStatus("Mobile", manual, mapping, false, []), "Mapped manually");
  assert.equal(fields.mappingStatus("Phone", manual, mapping, false, []), "Ignored");
  assert.deepEqual(fields.mappingProblems(headers, { ...mapping, Mobile: "phone" }, "contacts").duplicates, ["phone"]);
});

test("new files and entity switches discard stale suggestions while confirmed jobs retain valid choices", () => {
  const job = { id: "new", data_type: "contacts", headers: ["name", "standard_price", "type", "Mobile"],
    mapping: { confirmed: false, suggested_mapping: { name: "name", standard_price: "standard_price", type: "type", Mobile: "phone" } } };
  const contacts = fields.initialMapping(job);
  assert.deepEqual(contacts.mapping, { name: "name", standard_price: null, type: null, Mobile: null });
  const products = fields.initialMapping({ ...job, id: "other", data_type: "products", headers: ["Product Name", "SKU", "Cost"] });
  assert.deepEqual(products.mapping, { "Product Name": "name", SKU: "default_code", Cost: "standard_price" });
  assert.deepEqual(fields.mappingProblems(["Name"], { Name: "name" }, "products").missing, ["default_code"]);
  const saved = fields.initialMapping({ ...job, mapping: { confirmed: true, suggested_mapping: { name: "name", type: "type", Mobile: "phone" } } });
  assert.equal(saved.mapping.type, null);
  assert.equal(saved.mapping.Mobile, "phone");
});

test("existing product sample headers retain their expected mappings", () => {
  const headers = ["Product Code", "Item Name", "Product Group", "Selling Price", "Purchase Cost",
    "EAN / UPC", "Stock Type", "UOM", "Net Weight", "Remarks"];
  const mapping = fields.autoMapping(headers, "products");
  assert.deepEqual(Object.values(mapping), ["default_code", "name", "categ_id", "list_price", "standard_price",
    "barcode", "type", "uom_id", "weight", "description"]);
  assert.deepEqual(fields.mappingProblems(headers, mapping, "products"), { missing: [], duplicates: [], invalid: [], duplicateHeaders: [] });
});

test("Contacts template maps parent names and mixed files show guidance", async () => {
  const headers = guidance.CONTACT_TEMPLATE_HEADERS;
  assert.ok(headers.includes("parent_name"));
  assert.ok(!headers.includes("parent_ref"));
  assert.equal(fields.autoMapping(headers, "contacts").parent_name, "parent_id");
  const rows = guidance.CONTACT_TEMPLATE_ROWS.map(row => Object.fromEntries(headers.map((h, i) => [h, row[i]])));
  assert.equal(guidance.analyzePartnerRows(rows).mixed, true);
  const csv = new File(['name,company_type,parent_ref\n"Example, Ltd",company,\nAlex,person,PRT-001'], "test.csv");
  const preview = await previewFile.readPartnerPreview(csv);
  const analysis = guidance.analyzePartnerRows(preview);
  assert.equal(analysis.mixed, true);
  assert.deepEqual(guidance.parentReferenceWarnings({ parent_ref: "parent_id" }, analysis.referenceHeaders), ["parent_ref"]);
  assert.deepEqual(guidance.parentReferenceWarnings({ other: "parent_id" }, ["other"]), ["other"]);
  assert.deepEqual(guidance.parentReferenceWarnings({ parent_name: "parent_id" }, []), []);
  assert.equal(guidance.hasMissingParentMessage(["Parent company \'Acme\' was not found in Odoo."]), true);
  assert.equal(guidance.hasMissingParentMessage(["Invalid email"]), false);
});

test("CSV preview handles quoted cells and embedded newlines", () => {
  assert.deepEqual(guidance.parsePreviewCsv('name,notes\r\n"Alex, Morgan","First\nSecond"'), [
    { name: "Alex, Morgan", notes: "First\nSecond" },
  ]);
});

test("Contacts guidance explains one upload and two passes", async () => {
  const { PartnerWorkflowGuidance, ContactsTemplate, ParentRecoveryNotice } = await server.ssrLoadModule("/src/components/PartnerGuidance.tsx");
  const html = renderToStaticMarkup(createElement(PartnerWorkflowGuidance));
  assert.match(html, /One upload, two passes/);
  assert.match(html, /Pass 1 creates or updates companies/);
  assert.match(html, /Pass 2 links child contacts/);
  assert.match(html, /parent_name/);
  assert.doesNotMatch(html, /Option A|Option B|first\. Then import/);
  const template = renderToStaticMarkup(createElement(ContactsTemplate));
  for (const field of ["parent_name", "mobile", "external_id", "state_code", "country_code"]) assert.ok(template.includes(field));
  assert.match(renderToStaticMarkup(createElement(ParentRecoveryNotice)), /Re-run child rows/);
});

test("Contacts mapping retains parent reference and mobile hints and warns about ambiguous names", async () => {
  const { ColumnMappingReview } = await server.ssrLoadModule("/src/components/ColumnMappingReview.tsx");
  const props = {
    headers: ["name", "parent_ref", "mobile"],
    draft: { jobId: "job", dataType: "contacts", mapping: { name: "name", parent_ref: "parent_id", mobile: null }, decisions: {} },
    referenceHeaders: ["parent_ref"], confirmed: false, pending: false,
    onChange() {}, onConfirm() {}, onBack() {},
  };
  const html = renderToStaticMarkup(createElement(ColumnMappingReview, props));
  assert.match(html, /Name, not Reference/);
  assert.match(html, /Ambiguous parent company/);
  assert.match(html, /no separate/);
  assert.match(html, /Map mobile to phone/);
  const byName = renderToStaticMarkup(createElement(ColumnMappingReview, {
    ...props, headers: ["name", "parent_name"],
    draft: { ...props.draft, mapping: { name: "name", parent_name: "parent_id" } },
    referenceHeaders: [],
  }));
  assert.match(byName, /ambiguous/);
  assert.doesNotMatch(byName, /Name, not Reference/);
});

test("Tags default to unmapped and manual mapping warns with an unmap action", async () => {
  const { ColumnMappingReview } = await server.ssrLoadModule("/src/components/ColumnMappingReview.tsx");
  const headers = ["name", "Tags", "category_id"];
  const mapping = fields.autoMapping(headers, "contacts");
  assert.equal(mapping.Tags, null);
  assert.equal(mapping.category_id, null);
  const props = {
    headers, draft: { jobId: "job", dataType: "contacts", mapping: { ...mapping, Tags: "category_id" }, decisions: { Tags: "manual" } },
    referenceHeaders: [], confirmed: false, pending: false, focusCategory: true,
    onChange() {}, onConfirm() {}, onBack() {},
  };
  const html = renderToStaticMarkup(createElement(ColumnMappingReview, props));
  assert.match(html, /Missing tags in Odoo will skip the entire row/);
  assert.match(html, /Skip \/ Unmap/);
  assert.match(html, /mapping-row-highlight/);
  const unmapped = renderToStaticMarkup(createElement(ColumnMappingReview, { ...props, draft: { ...props.draft, mapping } }));
  assert.doesNotMatch(unmapped, /Missing tags in Odoo will skip/);
});

test("Validation badge follows fresh validation and tag blockers offer a mapping action", async () => {
  const { ValidationBadge, TagBlockerCallout } = await server.ssrLoadModule("/src/components/ValidationGuidance.tsx");
  const { validationOutcome, isMissingTagIssue } = await server.ssrLoadModule("/src/utils/tagValidation.ts");
  const valid = { is_valid: true, total_rows: 2, valid_rows: 2, error_rows: 0, warning_rows: 1, error_count: 0, warning_count: 1, issues: [] };
  const issue = { field: "category_id", message: "Partner tag 'VIP' was not found in Odoo.", severity: "error" };
  const invalid = { ...valid, is_valid: false, error_rows: 1, error_count: 1, issues: [issue] };
  assert.equal(isMissingTagIssue(issue), true);
  assert.equal(isMissingTagIssue({ ...issue, field: "email" }), false);
  assert.equal(validationOutcome(null, 0, false), null);
  assert.equal(validationOutcome(valid, 0, true), "pass");
  assert.equal(validationOutcome(valid, 1, true), "fail");
  assert.equal(validationOutcome(invalid, 0, true), "fail");
  assert.equal(validationOutcome(valid, 0, true), "pass");
  assert.match(renderToStaticMarkup(createElement(ValidationBadge, { outcome: "pass" })), /Validation successful/);
  assert.match(renderToStaticMarkup(createElement(ValidationBadge, { outcome: "fail" })), /Validation failed/);
  assert.equal(renderToStaticMarkup(createElement(ValidationBadge, { outcome: null })), "");
  const html = renderToStaticMarkup(createElement(TagBlockerCallout, { onBack() {} }));
  assert.match(html, /Unmap Tags \/ Category to import contacts now, or create missing tags in Odoo first/);
  assert.match(html, /Back to Field mapping/);
});

test("Tag recovery and template guidance retain partner recovery advice", async () => {
  const { ContactsTemplate, ParentRecoveryNotice } = await server.ssrLoadModule("/src/components/PartnerGuidance.tsx");
  const { isTagRecoveryIssue } = await server.ssrLoadModule("/src/utils/tagValidation.ts");
  assert.equal(isTagRecoveryIssue({ field: "category_id", message: "Missing tag" }), true);
  assert.equal(isTagRecoveryIssue({ field: "parent_id", message: "Parent company was not found" }), false);
  const html = renderToStaticMarkup(createElement(ParentRecoveryNotice, { parent: true, tags: true }));
  assert.match(html, /Contacts tab/);
  assert.match(html, /If rows failed only due to missing tags/);
  assert.match(renderToStaticMarkup(createElement(ContactsTemplate)), /exact existing Odoo tag names/);
});

test("progress uses sequential display numbers without changing internal step IDs", async () => {
  const { importProgress } = await server.ssrLoadModule("/src/utils/importProgress.ts");
  for (const [contacts, total, ids] of [
    [true, 8, [1, 2, 3, 4, 7, 8, 9, 10]],
    [false, 10, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]],
  ]) {
    assert.equal(importProgress(contacts, []).count, 0);
    for (let count = 0; count <= total; count++) {
      const progress = importProgress(contacts, ids.slice(0, count));
      assert.equal(progress.total, total);
      assert.equal(progress.count, count);
      assert.equal(progress.percent, count / total * 100);
      assert.deepEqual(progress.steps.map(step => step.n), ids);
      assert.deepEqual(progress.steps.map(step => step.display), ids.map((_, i) => i + 1));
    }
    assert.equal(importProgress(contacts, ids).displayStep(10), total);
  }
  assert.equal(importProgress(true, [1, 5, 6]).count, 1);
});

test("tour opens on first visit, persists dismissal and can be replayed", async () => {
  const { shouldOpenTour, completeTour, TOUR_STORAGE_KEY, IMPORT_TOUR } = await server.ssrLoadModule("/src/utils/importTour.ts");
  const values = new Map();
  const storage = { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value) };
  assert.equal(shouldOpenTour(storage), true);
  completeTour(storage);
  assert.equal(values.get(TOUR_STORAGE_KEY), "true");
  assert.equal(shouldOpenTour(storage), false);
  assert.equal(IMPORT_TOUR.length, 6);
  assert.match(IMPORT_TOUR[3].text, /parent_name/);
  // Replay is independent of the persisted first-visit flag.
  const { ImportTour } = await server.ssrLoadModule("/src/components/ImportTour.tsx");
  const previousWindow = globalThis.window;
  globalThis.window = { innerWidth: 1024, innerHeight: 768 };
  try {
    const html = renderToStaticMarkup(createElement(ImportTour, { onClose() {} }));
    for (const text of ["Company &amp; Destination", "Skip tour", "Back", "Next"]) assert.ok(html.includes(text));
  } finally {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  }
});

test("tooltips expose descriptions to keyboard and assistive technology", async () => {
  const { Tooltip } = await server.ssrLoadModule("/src/components/Tooltip.tsx");
  const { importProgress } = await server.ssrLoadModule("/src/utils/importProgress.ts");
  for (const step of importProgress(true, []).steps) {
    const html = renderToStaticMarkup(createElement(Tooltip, { text: step.description, block: true,
      children: createElement("button", null, step.label) }));
    assert.match(html, /aria-describedby=/);
    assert.match(html, /role="tooltip"/);
    assert.ok(html.includes(step.description));
  }
  const { Button } = await server.ssrLoadModule("/src/components/AppShell.tsx");
  const html = renderToStaticMarkup(createElement(Button, { tip: "Preview without writing to Odoo." }, "Run dry run"));
  assert.match(html, /Preview without writing to Odoo/);
  assert.match(html, /aria-describedby=/);
});

test("Contacts mobile can share the phone target without a disabled option", async () => {
  const { ColumnMappingReview } = await server.ssrLoadModule("/src/components/ColumnMappingReview.tsx");
  const headers = ["name", "phone", "mobile"];
  const mapping = { name: "name", phone: "phone", mobile: "phone" };
  assert.equal(fields.canAssignTarget("contacts", "phone", "mobile", { ...mapping, mobile: null }, headers), true);
  assert.deepEqual(fields.mappingProblems(headers, mapping, "contacts").duplicates, ["phone"]);
  const draft = { jobId: "job", dataType: "contacts", mapping, decisions: { mobile: "manual" }, phoneSource: "mobile" };
  assert.deepEqual(fields.submissionMapping(draft), { name: "name", phone: null, mobile: "phone" });
  const html = renderToStaticMarkup(createElement(ColumnMappingReview, {
    headers, draft, referenceHeaders: [], confirmed: false, pending: false, onChange() {}, onConfirm() {}, onBack() {},
  }));
  const mobile = html.split('aria-label="Odoo field for mobile"')[1].split("</select>")[0];
  assert.match(mobile, /<option value="phone" selected="">phone/);
  assert.doesNotMatch(mobile, /<option[^>]*value="phone"[^>]*disabled/);
  assert.ok(html.includes("Shared / Already mapped"));
  assert.equal(fields.canAssignTarget("products", "name", "other", { name: "name" }, ["name", "other"]), true);
});

test("validation actions place one continue after the issues table", async () => {
  const { ValidationActions, ValidationFooter } = await server.ssrLoadModule("/src/components/ValidationActions.tsx");
  const top = renderToStaticMarkup(createElement(ValidationActions, {
    pending: false, ready: true, validated: true, onBack() {}, onValidate() {},
  }));
  const footer = renderToStaticMarkup(createElement(ValidationFooter, {
    contacts: true, hasErrors: true, disabled: false, onContinue() {},
  }));
  const page = top + "<table>Validation issues</table>" + footer;
  assert.match(top, /← Back/);
  assert.match(top, /Run validation again/);
  assert.doesNotMatch(top, /Continue to dry run/);
  assert.equal((page.match(/Continue to dry run/g) ?? []).length, 1);
  assert.ok(page.indexOf("Continue to dry run") > page.indexOf("</table>"));
  assert.match(footer, /You can still continue. Dry run will show which rows can be imported/);
});

test("normalization orders companies and preserves role-specific values for all roles", async () => {
  const { normalizePartners } = await server.ssrLoadModule("/src/utils/normalizePartners.ts");
  const rows = [
    { name: " Alex ", is_company: "yes", parent_name: "  ACME   LTD ", partner_role: "", phone: " +1 202-555-0101 ", mobile: "123" },
    { name: "Acme Ltd", is_company: "company", parent_name: "", partner_role: "buyer", phone: "", mobile: "" },
    { name: "Solo", is_company: "individual", parent_name: "", partner_role: "supplier", phone: "", mobile: "" },
  ];
  const original = structuredClone(rows);
  const headers = Object.keys(rows[0]);
  for (const role of ["contact", "customer", "vendor", "both"]) {
    const result = normalizePartners(rows, headers, role);
    assert.deepEqual(result.rows.map(row => row.name), ["Acme Ltd", "Alex", "Solo"]);
    assert.equal(result.rows[0].is_company, "TRUE");
    assert.equal(result.rows[1].is_company, "FALSE");
    assert.equal(result.rows[1].company_type, "person");
    assert.equal(result.rows[1].parent_name, "Acme Ltd");
    assert.equal(result.rows[1].partner_role, role);
    assert.equal(result.rows[0].partner_role, "customer");
    assert.equal(result.rows[2].partner_role, "vendor");
    assert.equal(result.rows[1].phone, "+12025550101");
    assert.equal(result.rows[1].mobile, "123");
    assert.equal(result.counts.defaulted, 1);
    assert.equal(result.counts.conflicts, role === "customer" || role === "vendor" ? 1 : 0);
    assert.deepEqual(result.originalRows, original);
  }
  assert.deepEqual(rows, original);
});

test("aliases, conflicts and ambiguous or missing parents are reported without guessing", async () => {
  const { normalizePartners } = await server.ssrLoadModule("/src/utils/normalizePartners.ts");
  const rows = [
    { name: "ACME", company_type: "company", parent_name: "", partner_role: "c+v" },
    { name: "acme", company_type: "company", parent_name: "", partner_role: "general" },
    { name: "Child", company_type: "person", parent_name: "Acme", partner_role: "seller" },
    { name: "Other", company_type: "person", parent_name: "Missing", partner_role: "client" },
  ];
  const result = normalizePartners(rows, Object.keys(rows[0]), "both");
  assert.deepEqual(result.rows.map(row => row.partner_role), ["both", "contact", "vendor", "customer"]);
  assert.equal(result.rows[2].parent_name, "Acme");
  assert.equal(result.counts.review, 2);
  assert.match(result.issues[0].message, /Ambiguous parent_name/);
  assert.match(result.issues[1].message, /not found/);
  const conflict = normalizePartners([{ name: "A", partner_role: "both" }], ["name", "partner_role"], "vendor");
  assert.equal(conflict.rows[0].partner_role, "both");
  assert.match(conflict.issues[0].message, /Role conflict/);
});

test("reset keeps original rows and file bytes intact", async () => {
  const { normalizePartners, normalizedFile } = await server.ssrLoadModule("/src/utils/normalizePartners.ts");
  const { PartnerNormalizer } = await server.ssrLoadModule("/src/components/PartnerNormalizer.tsx");
  const original = new File(["name,is_company\n Alice ,yes"], "contacts.csv");
  const rows = [{ name: " Alice ", is_company: "yes" }];
  const result = normalizePartners(rows, ["name", "is_company"], "contact");
  const derived = normalizedFile(original, result);
  assert.equal(await original.text(), "name,is_company\n Alice ,yes");
  assert.deepEqual(result.originalRows, rows);
  assert.notEqual(await derived.text(), await original.text());
  const html = renderToStaticMarkup(createElement(PartnerNormalizer, {
    roleLabel: "Contact", available: true, pending: false, result, applied: true, onNormalize() {}, onUse() {}, onReset() {},
  }));
  assert.match(html, /Reset to original/);
  assert.match(html, /Before → After/);
  assert.match(html, /Needs review/);
});

test("normalization refuses ambiguous headers and extra unheaded cells", () => {
  assert.throws(() => guidance.parsePreviewCsv("name,name\nA,B", true), /duplicate/);
  assert.throws(() => guidance.parsePreviewCsv("name\nA,B", true), /without a header/);
});

test("every mapping dropdown exposes enabled entity choices and shared targets", async () => {
  const { ColumnMappingReview } = await server.ssrLoadModule("/src/components/ColumnMappingReview.tsx");
  for (const dataType of ["contacts", "products"]) {
    const headers = ["name", "phone", "mobile"];
    const draft = { jobId: "job", dataType, mapping: { name: "name", phone: dataType === "contacts" ? "phone" : null, mobile: null }, decisions: {} };
    const html = renderToStaticMarkup(createElement(ColumnMappingReview, {
      headers, draft, referenceHeaders: [], confirmed: false, pending: false, onChange() {}, onConfirm() {}, onBack() {},
    }));
    const selects = html.split("<select").slice(1).map(part => part.split("</select>")[0]);
    assert.equal(selects.length, headers.length);
    const expected = fields.dropdownFields(dataType);
    for (const select of selects) {
      for (const field of expected) assert.ok(select.includes(`value="${field}"`), field);
      assert.match(select, /Needs review/);
      assert.match(select, /Do not import this column/);
      assert.doesNotMatch(select, /disabled|aria-disabled|opacity-|blur-|pointer-events-none|text-muted/);
    }
    if (dataType === "contacts") {
      for (const field of ["phone", "mobile", "company_type", "is_company", "parent_name", "partner_role", "state_id", "country_id", "vat", "website", "function"]) {
        assert.ok(expected.includes(field), field);
      }
      assert.ok(selects[2].includes('value="phone"') && selects[2].includes("Shared / Already mapped"));
    }
  }
});

test("shared targets remain selectable and submit one explicit source", () => {
  const draft = { jobId: "job", dataType: "products", mapping: { Name: "name", A: "description", B: "description" },
    decisions: {}, preferredSources: { description: "B" } };
  assert.equal(fields.canAssignTarget("products", "description"), true);
  assert.deepEqual(fields.sharedTargets(Object.keys(draft.mapping), draft.mapping, "products"), [["description", ["A", "B"]]]);
  assert.deepEqual(fields.submissionMapping(draft), { Name: "name", A: null, B: "description" });
  assert.deepEqual(fields.submissionMapping({ ...draft, dataType: "contacts",
    mapping: { name: "name", phone: "phone", mobile: "mobile" }, preferredSources: { phone: "mobile" } }),
    { name: "name", phone: null, mobile: "phone" });
  assert.deepEqual(fields.mappingProblems(["name", "web"], { name: "name", web: "website" }, "contacts").invalid, ["website"]);
});
