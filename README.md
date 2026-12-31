# Odoo Inventory Import Utility
# Data Migration Utility — Frontend README

Frontend setup, run commands, and local service links for the `feature/contacts-import` branch (`data_migartion_utility/frontend`).

## Localhost Links

- **Frontend (Vite / React dev server):** `http://localhost:5173` (verify exact port in terminal output if already in use)
- **Backend API (FastAPI):** `http://127.0.0.1:8000` (Swagger docs: `http://127.0.0.1:8000/docs`)
- **Odoo 19 Web UI:** `http://localhost:8079` (confirm `xmlrpc_port` / `http_port` in `d:\odoo 19\server\odoo.conf`)

## Run Frontend

```powershell
cd "D:\Data Migration Utility\data_migartion_utility\frontend"
npm install
npm run dev
```

## Prerequisites (Run Backend & Odoo 19 First)

### 1. Start Odoo 19

```powershell
"d:\odoo 19\python\python.exe" "d:\odoo 19\server\odoo-bin" -c "d:\odoo 19\server\odoo.conf"
```

### 2. Start Backend API

Repo root (`D:\Data Migration Utility\data_migartion_utility`) se run karein:

```powershell
uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

## Frontend Highlights (`feature/contacts-import`)

- **Dynamic import progress:** 8 steps (`0/8`) for Contacts (`res.partner`) and 10 steps (`0/10`) for Products.
- **First-time guided tour & hover tooltips:** Onboarding walkthrough on first visit (replayable from UI) plus contextual hover tooltips on key controls and field mappings.
- **Validation & recovery UX:** Inline mapping warnings for missing tags (`category_id`), top-right validation badges, and recovery banners.

## Quick Verification

```powershell
cd "D:\Data Migration Utility\data_migartion_utility\frontend"
npm run build