# Odoo 19 Inventory Spreadsheet Import Utility

## Frontend Architecture and Workflow

This handover documents the React frontend as implemented in `frontend/`. It covers the browser application, its configuration, state, API calls, screens, and frontend verification. API paths are listed only to describe the frontend's HTTP dependencies; this document does not describe or configure the API service internals.

## 1. Purpose and User Experience

The frontend provides a guided product spreadsheet import workflow for `.xlsx` and `.csv` files. It lets an operator review source columns, edit suggested Odoo field mappings, configure UOM and category mappings, inspect validation findings, preview proposed changes, and explicitly confirm the final import action.

The UI supports **Products** as its current data type. Company and Odoo catalog values are loaded through the configured API; company/category/UOM IDs and conversion factors are not embedded as fixed frontend data. The browser does not contain Odoo API keys or PostgreSQL connection details.

## 2. Frontend Architecture and Stack

### Browser flow

```text
┌────────────────────────────────────────┐
│ Browser                                │
│ React + TypeScript + Vite               │
│                                        │
│ AppShell / Dashboard / Import Wizard   │
│ ImportWizardContext + sessionStorage   │
│ src/api Fetch client                   │
└────────────────────┬───────────────────┘
                     │ HTTP JSON or multipart form
                     │ VITE_API_BASE_URL
┌────────────────────▼───────────────────┐
│ Configured import API                  │
│ Frontend dependency / integration edge│
└────────────────────────────────────────┘
```

### Libraries and design

- React and React DOM `^19.3.1`, TypeScript `~6.0.3`, Vite `^8.4.0`.
- Custom dark SaaS CSS in `src/App.css` and `src/index.css`. Tailwind CSS is not configured.
- Fetch-based HTTP helpers in `src/api/client.ts`: JSON GET/POST/PUT, multipart POST, blob download, 30-second browser timeout, and normalized `ApiError` values.
- `ImportWizardContext` provides the active job, selected company, current step, completed steps, and retained reports. It persists workflow data to `sessionStorage` and `job_id`/`step` to URL query parameters.
- `useAsyncAction` prevents repeat submission of the same action while pending and exposes `isPending`/`isSubmitting` state.
- Navigation is a small pathname/popstate router. The implemented page paths are `/` (Dashboard), `/import` (New Import), and `/history` (Import History).
- No Framer Motion dependency is installed. CSS supplies the visual transitions.

### Frontend source layout

```text
frontend/
├── .env.example
├── README.md
├── eslint.config.js
├── index.html
├── package.json
├── package-lock.json
├── tsconfig.json
├── tsconfig.app.json
├── tsconfig.node.json
├── vite.config.ts
├── public/{favicon.svg,icons.svg}
└── src/
    ├── api/{client.ts,companies.ts,imports.ts,mappings.ts,uoms.ts}
    ├── assets/{hero.png,react.svg,vite.svg}
    ├── components/AppShell.tsx
    ├── context/{ImportWizardContext.tsx,ImportWizardState.ts}
    ├── hooks/{useAsyncAction.ts,useImportWizard.ts}
    ├── pages/{Dashboard.tsx,ImportHistory.tsx,ImportWizard.tsx}
    ├── types/import.ts
    ├── App.css
    ├── App.tsx
    ├── index.css
    └── main.tsx
```

## 3. Frontend Setup and Configuration

### Local development

The Vite development server normally starts at `http://localhost:5173`. The frontend README specifies Node.js `20.19+` or `22.12+` for the current Vite toolchain.

From PowerShell:

```powershell
Set-Location frontend
npm install
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
npm run dev
```

Vite prints the actual local URL when it starts. The API service must be running separately and reachable from the browser.

### Environment variable

`frontend/.env.example` contains the frontend API base URL:

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
```

`src/api/client.ts` uses this value and falls back to `http://127.0.0.1:8000` if it is unset. Every `VITE_*` value is available to browser code, so keep credentials out of frontend environment files. The API service's local address above is a connection target, not frontend configuration for its internal runtime.

### Frontend checks

Run from `frontend/`:

```powershell
npx tsc --noEmit
npm run lint
npm run build
```

`package.json` does not define an `npm test` script.

## 4. Frontend API Dependencies

The frontend wrappers are in `src/api/`. The paths below are the HTTP calls the UI depends on. The client serializes JSON for JSON helpers, uses `FormData` for uploads, and extracts a filename for downloads.

| Frontend function | HTTP request | Used by |
| --- | --- | --- |
| `getCompanies()` | `GET /odoo/companies` | Step 1 company selector. |
| `getOdooUoms()` | `GET /odoo/uoms` | Step 5 UOM catalog selector. |
| `uploadSpreadsheet(input)` | `POST /imports/upload` multipart fields `file`, `company_id`, `data_type`, optional `sheet_name` | Step 2 upload and Step 3 worksheet re-upload. |
| `getImportJob(jobId)` | `GET /imports/{job_id}` | Restore job state, open a history entry, and refresh after a run conflict. |
| `getImportHistory({limit, offset})` | `GET /imports?limit=…&offset=…` | Dashboard recent jobs and Import History pagination. |
| `updateColumnMapping(jobId, payload)` | `PUT /imports/{job_id}/mapping` JSON `{ mapping }` | Step 4 save confirmed field mapping. |
| `getUomMappings(jobId)` | `GET /imports/{job_id}/uom-mappings` | Step 5 suggestions, row counts, and available catalog values. |
| `updateUomMappings(jobId, payload)` | `PUT /imports/{job_id}/uom-mappings` | Step 5 save UOM actions and optional creation approval. |
| `getCategoryMappings(jobId)` | `GET /imports/{job_id}/category-mappings` | Step 6 suggestions and available categories. |
| `updateCategoryMappings(jobId, payload)` | `PUT /imports/{job_id}/category-mappings` | Step 6 save confirmed category decisions. |
| `validateImportJob(jobId)` | `POST /imports/{job_id}/validate` | Step 7 validation. |
| `dryRunImportJob(jobId)` | `POST /imports/{job_id}/dry-run` | Step 8 preview and refresh preview. |
| `runImportJob(jobId)` | `POST /imports/{job_id}/run` with `{ "confirm": true }` | Step 9, after the explicit confirmation dialog. |
| `downloadImportErrorsCsv(jobId)` | `GET /imports/{job_id}/errors.csv` | Step 10 Error CSV download. |

The category-mapping call returns category suggestions/catalog data used by the wizard; `mappings.ts` does not call the standalone `GET /odoo/categories` route. Saved field mappings are read through job details; there is no separate field-mapping GET wrapper.

The client turns HTTP, validation, timeout, and network failures into `ApiError` with a readable `message`, numeric `status`, and raw `details`. UI actions surface those errors through banners. The request timeout is 30 seconds; the UI does not implement request progress polling.

The frontend types in `src/types/import.ts` recognize these job states: `uploaded`, `mapping_confirmed`, `validated`, `validation_failed`, `dry_run_completed`, `running`, `completed`, `partially_completed`, `completed_with_errors`, and `failed`. Dry-run row actions are `CREATE`, `UPDATE`, `SKIP`, and `WARNING`; UOM choices are `use_existing`, `create_new`, and `reject`, with mapping states `suggested`, `needs_configuration`, `confirmed`, and `rejected`.

## 5. Ten-Step Frontend Workflow

All ten steps are implemented in `src/pages/ImportWizard.tsx`, with the stepper in the persistent wizard sidebar.

### Step 1 — Company and data type

The page loads companies through `getCompanies()` and renders the returned company names/currency. The operator chooses a company; Products is the fixed current data type. Company IDs are obtained from the API response, not constants in the UI.

### Step 2 — Spreadsheet upload

The file picker and drag/drop area accept `.xlsx` and `.csv`. Although `.xls` appears in the native file-picker accept list, client validation rejects it and displays a supported-format message. The selected file name and size are shown. While `uploadSpreadsheet()` is pending, the UI shows an indeterminate animation, not byte-accurate progress. API errors appear in an error banner.

The upload form includes the selected company, the `products` data type, and the file. A selected worksheet name is included only when provided.

### Step 3 — Spreadsheet preview

The UI displays file name, row count, detected headers, sample rows, and a worksheet selector when the active job has multiple sheets. The API sample is limited to the returned preview rows; the page's local page size is eight and does not fetch additional source rows. Choosing another worksheet re-uploads the selected file as another job.

### Step 4 — Dynamic field mapping

The page displays suggested mappings, highlights required fields, identifies unknown columns, and allows manual dropdown overrides. The supported Odoo field names exposed by the UI include `name`, `default_code`, `barcode`, `categ_id`, `list_price`, `standard_price`, `type`, `uom_id`, `weight`, `description`, `sale_ok`, and `purchase_ok`. The operator saves the mapping through `updateColumnMapping()` before continuing.

### Step 5 — Dynamic UOM mapping

The page loads UOM catalog entries and job-specific suggestions through `getOdooUoms()` and `getUomMappings()`. Each source UOM shows its name, row count, suggestion, and mapping state. The administrator can:

1. Choose **Use existing** and select a returned UOM by display name/ID.
2. Choose **Create new** and enter the new name, category, base/reference UOM, and conversion factor. The UI requires a positive factor and a separate approval checkbox before it sends the `create_in_odoo` option when saving.
3. Choose **Reject** to flag the source value and warn that dependent rows may not be imported.

No UOM IDs or conversion factors are hardcoded in frontend source.

### Step 6 — Product category mapping

The page loads job category suggestions and the available category choices through `getCategoryMappings()`. The operator chooses an existing category or rejects a value, then confirms the decisions with `updateCategoryMappings()`. The UI does not offer category creation.

### Step 7 — Data validation

The user starts validation with `validateImportJob()`. The page presents total, valid, error, and warning counts; an issue table shows row number, SKU, field, severity, and message, with filters for all, errors, or warnings. The UI allows continuing to dry run when row-level issues exist, so the operator can review which rows are eligible.

### Step 8 — Dry run preview

The user requests a dry run with `dryRunImportJob()`. The page shows `CREATE`, `UPDATE`, `SKIP`, and `WARNING` summary counts and a paginated row table with product/SKU, proposed action, matched product, reason, warnings, and fields to apply. A **Refresh preview** action requests the preview again. Proceeding to Step 9 requires the operator to select **Review final confirmation**.

### Step 9 — Final confirmation

The confirmation page shows the selected company and the dry-run counts, with a warning that the next action writes product changes. The **Run import on Odoo** action opens a confirmation dialog; only its explicit **Confirm and run** action calls `runImportJob()` with `{ confirm: true }`. The wizard does not auto-run after dry run.

The frontend handles a `409 Conflict` by closing the dialog and calling `getImportJob()` to refresh current state. If the job is terminal (`completed`, `partially_completed`, `completed_with_errors`, or `failed`), it routes to Step 10, disables repeat execution, and provides the Results/Error CSV path. Other conflicts show the refreshed state and require the operator to refresh status before another attempt. A normal run remains guarded by the action's pending lock.

### Step 10 — Results, Error CSV, and history

The page displays the final status, create/update/skip/fail counts, and any run warnings/errors retained in the current session. **Download Error CSV** calls `downloadImportErrorsCsv()`. Other actions open Import History or start a new import.

The Dashboard shows total job count, current wizard-context job/row information, file formats, and five recent jobs. Import History lists ten jobs per page and lets the operator open a job in Results. On reload, the frontend rehydrates job details through `getImportJob()`. The final report's row-level arrays are retained only in the session; if unavailable, the Results page explains this and directs the operator to the Error CSV.

## 6. Frontend State, Concurrency, and Security

- `ImportWizardContext` stores active `jobId`, selected `companyId`, current step, completed steps, and retained dry-run/run report state in `sessionStorage` under `odoo-import-wizard-v1`.
- The URL records `job_id` and `step`, allowing refresh/navigation to restore the workflow location. On reload with a job ID, the frontend requests job details; terminal jobs route to Step 10. Company selection and report data are kept in session storage rather than URL parameters.
- Persisted report arrays and dry-run items are capped at 100 entries. The full report is not kept in browser persistent storage beyond the current tab session.
- `useAsyncAction` uses an in-memory lock for a single action instance, and UI controls disable while pending. This protects against repeated clicks in the current page; it is not authentication, cross-tab locking, or a substitute for API-side execution safeguards.
- Frontend source and `.env.example` contain no Odoo credentials. Do not store secrets in `VITE_*` variables, since those values are exposed to the browser bundle.
- The confirmation dialog is an operator workflow safeguard, not a login or authorization system. Job IDs and imported product data should still be treated as operationally sensitive.

## 7. Frontend Verification and Sample Files

### Sample data for manual UI checks

| File | Frontend scenario |
| --- | --- |
| `sample_data/Odoo_Standard_Products.xlsx` | Canonical product headers such as Product Name, Internal Reference, Barcode, Product Category, Sales Price, Cost, Product Type, Unit of Measure, Weight, and Internal Notes. Check suggested mappings and the end-to-end wizard. |
| `sample_data/Company_Raw_Products.xlsx` | `Product_Master` worksheet with company-style headers such as Product Code, Item Name, Product Group, Selling Price, Purchase Cost, EAN / UPC, Stock Type, UOM, Net Weight, and Remarks. Check alias suggestions and manual mapping review. |
| `sample_data/Odoo_Product_Field_Mapping.xlsx` | Reference material for field names, aliases, and category/UOM examples; not a product upload file. |
| `sample_data/Product_Validation_Scenarios.xlsx` | Validation reference workbook; its first sheet starts with scenario summary data rather than normal product headers. |

### Frontend pre-commit checklist

- [ ] Confirm `git branch --show-current` is `frontend`.
- [ ] Review `git status --short`; stage only intended frontend files and this document.
- [ ] Keep `.env`, `.venv/`, and generated `node_modules/`/`dist/` out of frontend commits.
- [ ] Ensure `frontend/.env` contains only the API base URL and that no secrets appear in source, `.env.example`, browser storage, or build artifacts.
- [ ] Run `npx tsc --noEmit`, `npm run lint`, and `npm run build` from `frontend/`.
- [ ] Manually exercise the two product workbooks through preview, mapping, validation, dry run, explicit confirmation, results, and CSV download against an appropriate test environment.
- [ ] Verify a finished job cannot be run again and that its Results and Error CSV actions are available.

## Current Frontend Boundaries

The frontend does not provide `.xls` import, non-product workflows, full-file spreadsheet pagination, upload byte-progress reporting, run-progress polling, a standalone final-report fetch, category creation, or login/authentication. The API service must be reachable for company/catalog lookup and job actions; service deployment and credentials are outside this frontend document.
