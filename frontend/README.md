# Inventory Spreadsheet Import Utility — Frontend

React, TypeScript, and Vite UI for the FastAPI inventory import service. The browser communicates only with the FastAPI API; Odoo credentials and database access stay on the backend.

## Requirements

- Node.js 20.19+ or 22.12+ (required by the current Vite release)
- The FastAPI backend running at `http://127.0.0.1:8000`, or an API URL reachable by this browser

## Setup

From this directory, install frontend dependencies:

```powershell
npm install
```

Copy `.env.example` to `.env` and set `VITE_API_BASE_URL` to the reachable FastAPI base URL. The default is `http://127.0.0.1:8000`. This file is for the API URL only; never add Odoo credentials, API keys, or passwords to frontend environment files.

Start the development server:

```powershell
npm run dev
```

Vite prints the local URL, normally `http://localhost:5173`. The backend must allow this origin through its CORS configuration.

## Workflow

The wizard loads companies, UOMs, and category suggestions from FastAPI. It supports `.xlsx` and `.csv`, saves mappings through the API, validates and previews the import, and requires an explicit confirmation before it calls the live import endpoint. The backend does not accept `.xls` files. Changing the worksheet reuploads the selected file as a new import job because the API has no endpoint for changing a sheet on an existing job.

The active job ID, selected company, wizard step, completion state, and current-session dry-run/import report are preserved in session storage and the URL. Sensitive credentials are never stored in the browser.

## Checks

```powershell
npx tsc --noEmit
npm run lint
npm run build
```
