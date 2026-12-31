# Odoo 19 Inventory Spreadsheet Import Utility

## Purpose and problem this project solves

Product data often arrives in spreadsheets whose column names, order, and formatting differ. Preparing every file to match one rigid template creates manual work and makes migration error-prone. This utility guides an administrator through uploading a product spreadsheet, mapping its columns to Odoo product fields, resolving reference values, reviewing validation findings, previewing the planned changes, and explicitly authorizing execution.

The browser communicates with the FastAPI service. The service parses the spreadsheet, stores import-job state in SQLite, discovers Odoo metadata, and calls Odoo 19 through its JSON-2 API. The browser never connects directly to PostgreSQL or Odoo and contains no Odoo credentials. The design keeps the final write behind an explicit confirmation and allows eligible rows to proceed when other rows need to be skipped or reported.

## End-to-end architecture

```text
┌──────────────────────────────────────────────────────────────┐
│ Browser                                                      │
│ React 19 + TypeScript + Vite                                 │
│ Dashboard / Import Wizard / History                          │
│ ImportWizardContext + sessionStorage + URL state              │
│ Fetch API wrappers, typed request and response data           │
└──────────────────────────┬───────────────────────────────────┘
                           │ HTTP: JSON, multipart form, CSV
                           │ VITE_API_BASE_URL (default :8000)
┌──────────────────────────▼───────────────────────────────────┐
│ FastAPI service                                              │
│ Upload and job routes │ parser │ mapper │ validator           │
│ Dry-run classifier │ import runner │ error CSV               │
│ SQLite: job metadata, mappings, validation and error rows     │
└──────────────────────────┬───────────────────────────────────┘
                           │ Odoo JSON-2 API over HTTP(S)
                           │ server-side Bearer credential
┌──────────────────────────▼───────────────────────────────────┐
│ Odoo 19                                                      │
│ res.company │ product.category │ uom.uom                     │
│ product.template create/write and SKU lookups                 │
└──────────────────────────────────────────────────────────────┘
```

SQLite stores job/audit workflow data; it is not the Odoo product database. Product records remain in Odoo. The backend uses `product.template` for product lookup, creation, and update. The product variant records are managed by Odoo from their templates.

## Repository and technology layout

```text
repository/
├── backend/
│   ├── app/
│   │   ├── importer/       # Parser, field/category/UOM mapping, validation, dry run, runner
│   │   ├── odoo/           # Odoo JSON-2 client
│   │   ├── routes/         # Health/Odoo metadata and import API routes
│   │   ├── schemas/        # Pydantic request and response models
│   │   ├── config.py       # Backend environment configuration
│   │   ├── database.py     # SQLite job/error tables
│   │   └── main.py         # FastAPI application and CORS
│   ├── tests/              # Pytest unit and API workflow tests
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/            # Fetch client and endpoint wrappers
│   │   ├── components/     # App shell, navigation, status and common UI
│   │   ├── context/        # Wizard state model and React provider
│   │   ├── hooks/          # Wizard access and async action lock
│   │   ├── pages/          # Dashboard, Import Wizard, Import History
│   │   ├── types/          # TypeScript API and workflow types
│   │   ├── App.tsx
│   │   ├── App.css
│   │   └── index.css
│   ├── package.json
│   ├── vite.config.ts
│   └── README.md
├── sample_data/            # Product and validation example workbooks
├── .env.example            # Backend environment template; no real credentials
└── README.md
```

The repository has `main`, `backend`, and `frontend` branches. This document reflects the source tree in the inspected checkout; verify the active branch with `git branch --show-current` before branch-specific work.

### Backend responsibilities

- `backend/app/main.py` creates the FastAPI application, initializes upload storage and SQLite at startup, and allows the local Vite origins `http://localhost:5173` and `http://127.0.0.1:5173` through CORS.
- `backend/app/routes/imports.py` implements upload, job details/history, mapping confirmation, validation, dry run, final run, and Error CSV endpoints.
- `backend/app/importer/parser.py` reads `.xlsx` with OpenPyXL/Pandas and `.csv` with Pandas. It normalizes headers and cells, skips completely empty rows, stores a 5-row sample, and preserves spreadsheet row numbers. Workbook sheets are discoverable and one selected sheet is parsed per job.
- `backend/app/importer/mapper.py` suggests Odoo field mappings from recognized header aliases. Administrators can change the mapping; the backend validates required and duplicate mappings.
- `backend/app/importer/validator.py` performs local field checks. `odoo_validator.py` adds checks against Odoo categories, units, existing SKUs, and company ownership, and contains the read-only dry-run classification.
- `backend/app/importer/uom_mapper.py` and `category_mapper.py` create suggestions from live Odoo values and validate administrator-confirmed choices. UOM conversion input is validated; the service does not assume a conversion factor for an unfamiliar label.
- `backend/app/importer/runner.py` rechecks company access, processes rows in configured batches, skips invalid or unsafe rows, matches existing products by SKU, and calls the Odoo client for create/update operations.
- `backend/app/odoo/client.py` sends authenticated `POST /json/2/{model}/{method}` requests with server-side Bearer authorization and an Odoo database header. Company-scoped requests use `allowed_company_ids` in the request context.
- `backend/app/database.py` stores import jobs and row errors in SQLite. Uploaded files are stored under the configured upload directory.

### Frontend responsibilities

- `frontend/src/api/client.ts` centralizes Fetch requests, timeout handling, JSON/form-data handling, downloads, and normalized API errors. The wrappers in `companies.ts`, `uoms.ts`, `imports.ts`, and `mappings.ts` describe the frontend’s calls to FastAPI.
- `frontend/src/types/import.ts` supplies TypeScript types for API data and workflow states.
- `ImportWizardContext.tsx` and `ImportWizardState.ts` maintain the active job, company, step, completion flags, and current-session reports. `useImportWizard.ts` exposes that state to pages. The context persists state in `sessionStorage` and stores job/step navigation in the URL; job details are reloaded from the service when possible.
- `useAsyncAction.ts` provides a per-action pending lock so the UI disables repeat submissions while a mutation is in progress. Backend state checks remain the authority for whether a transition is allowed.
- `ImportWizard.tsx` implements the ten-step workflow. `Dashboard.tsx` and `ImportHistory.tsx` list prior work and reopen job details. `AppShell.tsx` provides the shared navigation and layout. Styling is custom dark SaaS CSS; Tailwind and Framer Motion are not dependencies.

## Local setup

### Backend service

The FastAPI default URL is `http://127.0.0.1:8000`; interactive API docs are at `http://127.0.0.1:8000/docs`, and the OpenAPI JSON is at `http://127.0.0.1:8000/openapi.json`.

From the repository root in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
Copy-Item .env.example .env
# Edit .env locally with authorized Odoo settings. Never commit it.
uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

Backend settings are read by `backend/app/config.py` from `.env` and the process environment:

| Variable | Purpose |
| --- | --- |
| `APP_ENV` | Runtime environment label; defaults to `development`. |
| `UPLOAD_DIR` | Uploaded spreadsheet storage; defaults to `backend/uploads`. |
| `MAX_UPLOAD_SIZE` | Upload size limit in bytes; defaults to 10 MiB. |
| `DATABASE_URL` | SQLite job database URL; defaults to `sqlite:///./backend/import_utility.db`. |
| `ODOO_URL` | Odoo server base URL. |
| `ODOO_DB` | Odoo database identifier. |
| `ODOO_API_KEY` | Server-side Odoo JSON-2 credential. Keep secret. |
| `ODOO_TIMEOUT_SECONDS` | Odoo HTTP timeout; defaults to 30 seconds. |
| `IMPORT_BATCH_SIZE` | Rows processed per batch; defaults to 20, maximum 500. |

The checked-in root `.env.example` is the starting point for backend configuration. Populate Odoo values only in a local, untracked `.env`. Do not copy backend secrets into `frontend/.env`, `VITE_*` variables, browser storage, or frontend build output.

### Frontend application

The Vite development server normally runs at `http://localhost:5173`. From PowerShell:

```powershell
Set-Location frontend
npm install
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
npm run dev
```

`frontend/.env.example` sets `VITE_API_BASE_URL=http://127.0.0.1:8000`. The Fetch client falls back to the same URL if it is unset. This value is public browser configuration; it must contain no credentials. The current Vite toolchain expects Node.js `20.19+` or `22.12+` as listed in `frontend/README.md`.

## API and data flow

The FastAPI service is the only API boundary used by the browser. Request and response schemas live in `backend/app/schemas/`; route implementations are in `backend/app/routes/`. The following table summarizes the implemented routes and their workflow role.

| Method and path | Purpose and important data |
| --- | --- |
| `GET /health` | Service health. |
| `GET /odoo/health` | Odoo configuration/connectivity status. |
| `GET /odoo/companies` | Dynamic company list (`id`, `name`, currency name). |
| `GET /odoo/uoms` | Dynamic UOM catalog including Odoo IDs and relative conversion metadata. |
| `GET /odoo/categories` | Dynamic product category catalog. |
| `POST /imports/upload` | Multipart fields: `file`, positive `company_id`, `data_type` (only `products` is supported), optional `sheet_name`. Returns a job ID as `id`, file metadata, headers, preview rows, suggested mapping, and initial validation summary. |
| `GET /imports?limit=20&offset=0` | Paginated job history. `limit` is 1–100; `offset` is non-negative. |
| `GET /imports/{job_id}` | Job metadata, status, mapping, validation summary/issues, counts, timestamps, and job error message. |
| `PUT /imports/{job_id}/mapping` | JSON `{ "mapping": { "Excel header": "Odoo field or null" } }`; confirms the administrator’s column mapping. |
| `GET /imports/{job_id}/uom-mappings` | Returns detected spreadsheet UOM values, row counts, suggestions, and Odoo UOM choices. |
| `PUT /imports/{job_id}/uom-mappings` | JSON `mappings` entries with `excel_value`, `action`, and action-specific target or new-UOM fields; supports `confirm` and `create_in_odoo`. |
| `GET /imports/{job_id}/category-mappings` | Returns detected category values, counts, suggestions, and Odoo categories. |
| `PUT /imports/{job_id}/category-mappings` | JSON `mappings` entries with `excel_value`, `action`, and, for `use_existing`, `target_category_id`; supports `confirm`. |
| `POST /imports/{job_id}/validate` | Validates confirmed mappings against local rules and live Odoo references. Returns a status and row/field issues. |
| `POST /imports/{job_id}/dry-run` | Read-only operation preview. Returns counts and row actions `CREATE`, `UPDATE`, `SKIP`, or `WARNING`, with reasons and fields to apply. |
| `POST /imports/{job_id}/run` | Actual import. Requires JSON `{ "confirm": true }` and a completed dry run. Returns status, counts, timestamps, skipped rows, failures, and warnings. |
| `GET /imports/{job_id}/errors.csv` | Downloads persisted error/skip rows as CSV. Warning-only rows are not included in this CSV. |

The endpoint list is taken from the checked-in routers, not just the reference handover. Confirm the live service’s OpenAPI schema if the deployed backend differs from this checkout.

## Ten-step import lifecycle

| Step | User action and frontend behavior | Backend work and state |
| --- | --- | --- |
| **1. Company and data type** | The wizard fetches companies and lets the operator select one. The supported data type is Products. | `GET /odoo/companies` reads available companies from Odoo. No company name or ID is hardcoded. |
| **2. Upload** | Select or drop an `.xlsx`/`.csv` file and start upload. The page shows file details, a pending indicator, and API/format errors. | `POST /imports/upload` validates size/extension/data type, stores the upload, parses it, proposes mappings, runs initial local validation, and creates a SQLite job. |
| **3. Preview** | Review headers, row count, first sample rows, and sheet names. Selecting a different worksheet reuploads the file and creates a new job. | The upload response provides a five-row sample. Excel sheet names are discovered by the parser. There is no endpoint to change a sheet on an existing job. |
| **4. Field mapping** | Review suggested aliases, required fields, and unknown columns; change selections and confirm. | `PUT /imports/{job_id}/mapping` validates and stores the mapping; later job operations require confirmation. |
| **5. UOM mapping** | Review Excel UOM values/counts, dynamically loaded Odoo UOMs, and choose existing, explicitly configure/create, or reject. | `GET/PUT /imports/{job_id}/uom-mappings` handles choices. New units are created only when confirmation and `create_in_odoo` are both provided; validation checks category compatibility and a positive conversion factor. |
| **6. Category mapping** | Review category suggestions and select a live Odoo category or reject the source value. | `GET/PUT /imports/{job_id}/category-mappings` supplies suggestions and stores confirmed choices. Categories are not created by this workflow. |
| **7. Validation** | Review total/valid/error/warning counts and filter row-level issues. Row errors do not automatically prevent a dry run of eligible rows. | `POST /imports/{job_id}/validate` checks required values and types, mapped references, duplicate/ambiguous SKU conditions, and company safety against Odoo. Job status becomes `validated` or `validation_failed`. |
| **8. Dry run** | Review proposed CREATE/UPDATE/SKIP/WARNING actions, reason, matched Odoo product, warnings, and fields to apply. | `POST /imports/{job_id}/dry-run` rechecks prerequisites and Odoo references, then stores a preview and sets `dry_run_completed`. It does not create or update products. |
| **9. Explicit final confirmation** | Review the selected company and operation counts. Confirm in the modal to authorize the live write. | Only `POST /imports/{job_id}/run` with `confirm: true` starts execution. The route requires `dry_run_completed`, claims the job as `running`, and rejects repeated/in-flight execution with `409 Conflict`. |
| **10. Results and history** | Review terminal status, created/updated/skipped/failed counts, run messages, and download Error CSV. Dashboard and History reopen jobs. | The runner stores final counts/report and row errors in SQLite. `/imports` returns paginated history; `/imports/{job_id}` returns job details; `/errors.csv` exports skip/error records. |

## How rows are validated and written

1. The mapping engine uses known header aliases to suggest product fields. The administrator can adjust the mapping. Required target fields include product name, SKU (`default_code`), category (`categ_id`), and sales price (`list_price`).
2. The validator normalizes mapped values, parses numeric values, resolves category and UOM labels against Odoo, checks business constraints, and looks up SKUs. Validation findings are associated with spreadsheet row numbers and stored for review.
3. The dry-run classifier compares each SKU with Odoo products and applies company-safety checks. It classifies rows without issuing product create/write calls.
4. On `/run`, the runner confirms that the configured Odoo user can access the selected company, revalidates rows and references, and fetches existing products in batches. New products are created through `product.template.create`; eligible existing products in the selected company are updated through `product.template.write` using non-empty mapped values. The create values include the selected `company_id`, and Odoo requests are scoped with `allowed_company_ids`.
5. Rows with errors, rejected/unresolved references, duplicate SKUs in the input, ambiguous Odoo SKU matches, shared products, products belonging to another company, or unsupported multiple-variant matches are skipped or recorded as failures rather than updated. A connection timeout during create is not blindly retried, because the outcome may be uncertain and retrying could create a duplicate.
6. Final status values generated by the runner are `completed` when there are no skips/failures, `partially_completed` when at least one product succeeded alongside skips/failures, and `failed` when no product succeeded and some work failed/skipped. A warning can be recorded without changing the final status by itself.

### Persistence and result visibility limitation

The current Odoo client receives the generated `product.template` ID from `create`, and uses the known template ID for `write`. However, the current runner discards those per-row IDs, the `ImportRunReportResponse` schema does not include product identities, and `GET /imports/{job_id}` does not expose the persisted `run_report_json`. Therefore the current UI can show aggregate counts and row errors but cannot present a durable table proving each created/updated SKU and its Odoo template ID after a reload. Verify written products in Odoo by searching `Inventory → Products → Products` using the SKU and selected company. Adding per-product identities to the response/detail contract would be a separate backend/frontend enhancement.

## Job statuses and failure handling

The backend writes these workflow states:

| Status | Meaning |
| --- | --- |
| `uploaded` | File parsed and job created; mappings still need confirmation. |
| `mapping_confirmed` | Field mapping accepted. |
| `validated` | Latest validation found no row-level errors. |
| `validation_failed` | Validation reported one or more row-level errors; eligible rows may still proceed after prerequisites. |
| `dry_run_completed` | Read-only preview completed and can be reviewed before execution. |
| `running` | Final execution was claimed and is in progress. |
| `completed` | Run completed without skips or failures. |
| `partially_completed` | Some products were written and some rows were skipped or failed. |
| `failed` | No products were written and the job could not complete successfully. |

The run route also recognizes `completed_with_errors` as a terminal status for repeat-run conflict handling, but the current runner does not generate that status. Mapping entry states are `suggested`, `needs_configuration`, `confirmed`, and `rejected`; UOM mapping actions are `use_existing`, `create_new`, and `reject`.

Errors from FastAPI/Odoo are surfaced as HTTP errors and converted by the frontend Fetch client to a readable `ApiError`. The frontend uses an `AbortController` timeout, presents errors in the relevant workflow screen, and refreshes job details after a run conflict. `409` can mean a job is already running, already terminal, or its state changed concurrently. A `400` from a workflow route can indicate a missing prerequisite, such as unconfirmed mappings or no completed dry run. Odoo access/network failures are translated by backend routes to service/gateway errors.

## State, concurrency, and security boundaries

- The frontend persists the active `job_id`, company selection, step, completion state, and capped report/preview information in the current tab's `sessionStorage`; the URL carries job/step navigation information. On reload, job metadata is fetched from `GET /imports/{job_id}` where available.
- `useAsyncAction` locks a mutating control while that specific action is pending. The backend independently guards the final run transition in SQLite and rejects a repeat or concurrent run.
- Odoo URL/database/API key exist only in backend configuration. The frontend receives business data, never credentials.
- Company, category, and UOM choices are discovered dynamically. Backend checks enforce selected-company access and block unsafe cross-company updates.
- The confirmation dialog is a workflow safeguard, not an authentication/authorization layer. Protect the FastAPI service appropriately in any shared or production deployment.
- SQLite and uploaded files are local service data. Back them up and restrict access according to the deployment environment; they do not replace Odoo's product persistence.

## Design notes and current boundaries

The handover references supplied with this project describe the product goal and expected interaction. The checked-in code is more specific and takes precedence where an expectation differs:

- Supported file extensions are `.xlsx` and `.csv`; `.xls` is rejected by the backend.
- Upload shows a pending/indeterminate state but does not report byte-level upload progress.
- The preview is the backend-provided sample (up to five rows); the frontend paginates that local sample/list and does not fetch the complete workbook in pages.
- The interface currently handles product imports only. Data types other than `products` receive a `400` response.
- Category mappings select or reject existing categories; the wizard does not create new categories.
- There is no authentication flow in the frontend described here, no standalone result-report retrieval endpoint, and no per-row Odoo product ID in the current final API schema.
- Import execution updates product templates through `product.template`; it does not directly call `product.product` create/write methods.

## Verification and manual test plan

### Automated checks

From the repository root, run backend tests:

```powershell
.\.venv\Scripts\pytest.exe -q
```

From `frontend/`, run:

```powershell
npx tsc --noEmit
npm run lint
npm run build
```

### Manual workflow

1. Start FastAPI and Vite using the commands above. Confirm `/docs` loads and the dashboard can retrieve companies/import history.
2. Start a new import and select a company returned by the API.
3. Upload `sample_data/Odoo_Standard_Products.xlsx` to exercise conventional headers and `sample_data/Company_Raw_Products.xlsx` to exercise company-specific headers and aliases. Inspect sheet names, headers, sample rows, file errors, and suggested mappings.
4. Confirm or correct field mappings. Review UOM and category suggestions, then explicitly save the desired choices. If exercising new UOM creation, use a non-production Odoo environment and administrator-confirmed category/reference/factor values.
5. Run validation and inspect summary and row-level issues. Continue to dry run where the backend accepts the job-level prerequisites.
6. Run dry run and confirm that its actions and reasons match the source data and current Odoo catalog. No product write should occur during this step.
7. Review the selected company and counts in Step 09. Use the explicit confirmation dialog only for an authorized test import.
8. Review Step 10 counts, messages, and Error CSV. Then open Odoo **Inventory → Products → Products**, select the same company, and search for the imported SKU. The current API does not return a per-row Odoo ID table, so verify by product/SKU in Odoo.
9. Open the job again from Import History and check the restored status/details. Confirm a finished job cannot be run a second time.

`sample_data/Product_Validation_Scenarios.xlsx` and `sample_data/Odoo_Product_Field_Mapping.xlsx` are additional reference workbooks; inspect their sheet layout before using them as product uploads. Do not execute test imports against production Odoo data.
