# IT Inventory Management

Excel-like inventory management app for IT hardware. Run locally with SQLite, or deploy to **Vercel** with **PostgreSQL** for a hosted URL.

## What it includes

- Spreadsheet-style item and people editing
- Full hardware fields: asset tag, serial, model, manufacturer, category, location
- Checkout / return flows with quantity and notes
- Assignment snapshot (who currently has what)
- Activity/audit log (timestamped movement history)
- Stock adjustments (+/-) with reason and note
- Low-stock monitoring and reorder report
- Dashboard KPIs (checked out units, low stock count, movement count)
- CSV export and CSV import (bulk create/update by `asset_tag`)
- **Local:** SQLite (single file, `inventory.sqlite`)
- **Vercel:** PostgreSQL via `DATABASE_URL` (persistent; required for serverless)

## Tech stack

- Python + Flask
- SQLAlchemy ORM
- SQLite (local) or PostgreSQL (Vercel / production)
- HTMX + Bootstrap UI

## Deploy on Vercel

Serverless functions do **not** keep a writable SQLite file between requests, so production uses **PostgreSQL** when `DATABASE_URL` (or `POSTGRES_URL`) is set.

1. Push this repo to GitHub (already at [RvdRiet/Inv_management](https://github.com/RvdRiet/Inv_management)).
2. In [Vercel](https://vercel.com), **Add New Project** → import that repository.
3. Add a **Postgres** database (Vercel Marketplace: **Neon**, **Supabase**, or **Vercel Postgres**). Copy the connection string.
4. In the Vercel project → **Settings → Environment Variables**, set:
   - `DATABASE_URL` = your Postgres URL (often provided automatically if you link the DB to the project)
   - `SECRET_KEY` = a long random string (for Flask sessions)
5. Deploy. Vercel will use `api/index.py` and `vercel.json` to route all traffic to the Flask app.

After deploy, open your production URL. Tables are created on first request (`create_all`).

**Local dev unchanged:** run `python app.py` without `DATABASE_URL` to keep using SQLite.

## Setup (Windows PowerShell)

1. Install Python 3.11+ from [python.org](https://www.python.org/downloads/windows/) and make sure it is on `PATH`.
2. In this folder, run:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

3. Open: [http://127.0.0.1:5000](http://127.0.0.1:5000)

## Core pages

- `Dashboard` - KPI view for operations
- `Items` - spreadsheet-like master inventory and movement actions
- `People` - assignees (employees/customers/vendors)
- `Assignments` - current ownership/possession snapshot
- `Reorder` - low-stock list for replenishment
- `Activity` - movement/audit history

## CSV import format

Import accepts headers:

`asset_tag,name,category,manufacturer,model,serial_number,location,status,quantity_on_hand,min_stock,notes`

Rules:

- `name` is required
- if `asset_tag` matches an existing item, that item is updated
- blank/new `asset_tag` creates a new record

## Recommended operational workflow

1. Add all items in `Items` (or import CSV)
2. Add all people in `People`
3. Use `Checkout` / `Return` on each item row
4. Use `Adjust` only for manual corrections, stock counts, or damage/write-off
5. Review `Assignments` and `Reorder` daily
6. Keep `Activity` as immutable audit history

## Industry-standard areas this app now covers

- Asset tracking (tags/serials)
- Custody chain (who has which asset)
- Movement auditing (checkout, return, adjust)
- Stock controls (on-hand vs checked-out vs available)
- Reorder thresholding
- Bulk data portability (CSV import/export)

## Next enhancements (if you want)

- Role-based authentication (admin/staff/read-only)
- Barcode/QR label generation + scanner workflow
- Purchase orders, suppliers, and RMA lifecycle
- Warranty expiration and maintenance scheduling
- Multi-location transfers and stocktakes/cycle counts
- Automated backup and restore UI
