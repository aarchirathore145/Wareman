# Wareman

Wareman tracks stock by SKU, lot, and pallet in a single warehouse. The React app
shows where stock is and gives operators a record of what moved, when, and why.

## Features

- A 25-cell warehouse map with rack capacity, zone rules, maintenance blocks, and a dock.
- Receiving, put-away, rack transfers, outbound staging, and dispatch.
- Product catalog, stock search, stock counts, adjustment approvals, and lot expiry alerts.
- Role-based access, movement and audit history, inventory reports, and CSV exports.

The frontend uses React 19, TypeScript 5.9, Vite 7, and Mantine 8. The API uses
Django 5.2 LTS and Django REST Framework 3.16 with PostgreSQL.

## Prerequisites

- Python 3.12 with `venv` and pip.
- Node.js 24 with npm. The locked toolchain also supports Node 22.13+ on 22.x
  and 20.19+ on 20.x.
- A running PostgreSQL server (14 or newer) and the PostgreSQL client tools.
  Use a database with a Unicode-aware locale, such as `C.UTF-8` where available.
  The local role needs permission to create the database and a separate test database.
  [Django database support](https://docs.djangoproject.com/en/5.2/ref/databases/#postgresql-notes)

## Run Revision 2 locally

Clone the repository and open two terminals at its root. The commands use a Bash-compatible shell.

```bash
git clone https://github.com/aarchirathore145/Wareman.git
cd Wareman
```

### Backend

Create a fresh database and install the backend dependencies. If `wareman_dev`
already exists, choose another name and use it throughout this setup.

```bash
createdb wareman_dev
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

Edit `backend/.env`. Replace the existing settings below and fill in a different
local demo password for each role. Passwords must be 12–128 characters with no whitespace.

```dotenv
DJANGO_DEBUG=true
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
CORS_ALLOWED_ORIGINS=http://127.0.0.1:5173
DATABASE_URL=postgresql:///wareman_dev
SQLITE_PATH=
EVAL_ADMIN_PASSWORD=
EVAL_TECHNICIAN_PASSWORD=
EVAL_AUDITOR_PASSWORD=
```

The example uses your local PostgreSQL user and default Unix socket. For TCP
with password authentication, use
`postgresql://YOUR_USER:YOUR_PASSWORD@127.0.0.1:5432/wareman_dev` and URL-encode
reserved characters in your credentials. Leave `SQLITE_PATH` empty so Django
uses `DATABASE_URL`. Debug mode supplies a development key. Set
`DJANGO_SECRET_KEY` for hosting and keep `.env` out of Git.

From `backend/`, apply migrations, seed the three demo accounts and sample
inventory, and start the API. If you chose a different database name, pass it to
`--confirm-database`.

```bash
python manage.py migrate --noinput
python manage.py seed_revised_demo --confirm-database wareman_dev
python manage.py runserver 127.0.0.1:8000
```

The [health endpoint](http://127.0.0.1:8000/health/) reports the database status.
[Swagger UI](http://127.0.0.1:8000/api/docs/) documents the API.

### Frontend

From the repository root in the second terminal:

```bash
cd frontend
npm ci
cp .env.example .env.local
npm run dev
```

`.env.local` sets `VITE_API_BASE_URL=http://127.0.0.1:8000`. If you change the API
port, update that value. If you change the frontend origin, update the backend's
`CORS_ALLOWED_ORIGINS`.

Open [http://127.0.0.1:5173](http://127.0.0.1:5173) and sign in with the password
you configured for the corresponding account.

| Role | Email | Password setting |
| --- | --- | --- |
| Administrator | `demo_admin@example.test` | `EVAL_ADMIN_PASSWORD` |
| Technician | `demo_technician@example.test` | `EVAL_TECHNICIAN_PASSWORD` |
| Auditor | `demo_auditor@example.test` | `EVAL_AUDITOR_PASSWORD` |

## Tests and API types

Run `python -m pytest` from `backend/` with the virtual environment active.
The backend suite includes pure unit tests, database integration tests and
PostgreSQL concurrency tests. Run it against a disposable PostgreSQL database
for row-lock and transaction coverage. SQLite is suitable for a quick check of
ordinary behavior. Before submitting a change, run `ruff check .`,
`python manage.py check` and `python manage.py makemigrations --check --dry-run`.

From `frontend/`, run `npm run lint`, `npm run typecheck`,
`npm run test:unit` and `npm run build` after `npm ci`.

For revised browser tests, create a separate empty PostgreSQL database,
set the API's `DATABASE_URL` to it, and keep the demo credentials in the API
environment. With the backend virtual environment active, run from `backend/`:

```bash
createdb wareman_browser
export DATABASE_URL=postgresql:///wareman_browser SQLITE_PATH=
python manage.py migrate --noinput
python manage.py enable_revised_layout --confirm-database wareman_browser
python manage.py seed_demo --skip-history
export REVISED_BROWSER_FIXTURE_DATABASE=wareman_browser
python manage.py shell -c 'from tests.revised_browser_fixtures import seed; seed()'
python manage.py shell -c 'from tests.catalog_browser_fixtures import seed; seed()'
python manage.py runserver 127.0.0.1:8000
```

With the frontend running, copy `.env.e2e.example` to `.env.e2e` in `frontend/`
and set the same role credentials as the test API. Keep the API and UI URLs
in sync. From `frontend/`:

```bash
npm run test:install
E2E_WAREHOUSE_MODE=revised npm test
```

To run the legacy browser coverage, use another fresh database, run migrations
and `python manage.py seed_demo`, and use `E2E_WAREHOUSE_MODE=legacy npm test`.

When the API schema changes, generate `schema.yml` with
`python manage.py spectacular --file schema.yml` from `backend/`, then run
`OPENAPI_SOURCE=../backend/schema.yml npm run api:types` from `frontend/`.
Commit the generated TypeScript API types.

## Architecture

[`backend/`](backend/) contains the Django API, migrations, and tests.
The accounts app owns authentication, current-account checks, and role
capabilities. DRF validates request inputs and passes stock commands to domain
services. The shared executor checks permissions and locks affected PostgreSQL
rows in a consistent order. Stock balances, occupancy, movements, and ledger
entries commit together. Recorded outcomes make authorized retries safe,
including terminal business rejections recorded after stock rollback.

Pallet identity is permanent. Pallet and lot balances track the on-hand units
through inbound staging, storage, and outbound staging. Occupancy records
track physical rack placement independently. Read selectors supply
role-scoped views and reports. [`frontend/`](frontend/) contains the React
UI, typed API client, and unit and browser tests. It displays the API's stock
and capacity figures.

## Evaluator and sample CSVs

For a revised demonstration, follow the local setup with PostgreSQL and
`seed_revised_demo`. Start the API in `backend/`. Build the UI in
`frontend/` with `VITE_API_BASE_URL` set to the API origin, then run
`npm run preview -- --host 127.0.0.1` (port 5173 by default).
The API must allow the preview origin through CORS.

The [evaluator manifest](backend/evaluation.json) uses `backend/` as the API
working directory, `seed_demo` for legacy evaluation, and `/health/` for
readiness. Use `frontend/` for UI commands. The revised demo and browser
fixtures each use separate databases. Confirm the external runner's setup and
working-directory contract before changing its bootstrap.

To produce the two Revision 2 sample exports, sign in as an Administrator or
Auditor on the seeded demo, open the dashboard and set the desired filters and
movement period. Select **Download inventory CSV** and **Download movement CSV**.
The browser saves `wareman-inventory.csv` and `wareman-movements.csv`.
Keep the files out of Git and submit them separately. From `backend/`,
`python manage.py reconcile_stock_ledger` checks demo balances against the ledger.

## Deployment

Use the [API Render blueprint](backend/render.yaml) and the
[UI Render blueprint](frontend/render.yaml) as separate services. The API builds
from `backend/`, runs Gunicorn, and uses persistent PostgreSQL. The UI builds
from `frontend/` with `VITE_API_BASE_URL` set to the hosted HTTPS API origin.
Configure `DJANGO_DEBUG=false`, a managed `DJANGO_SECRET_KEY`, `DATABASE_URL`,
`DJANGO_ALLOWED_HOSTS`, HTTPS UI origins in `CORS_ALLOWED_ORIGINS`, and
`CSRF_TRUSTED_ORIGINS` where required. Set the approved warehouse time zone
through `WAREHOUSE_TIME_ZONE` when it differs from the Asia/Kolkata default.
Keep demo credentials local.

Back up the database and rehearse the upgrade. In the approved release, run
`python manage.py migrate --noinput` once and verify `/health/`, ledger
reconciliation, role permissions, SPA deep links, CORS, and exports. Resolve
legacy data collisions and opening balances before exposing revised stock
controls. Cut over the API and UI together, including receiving and put-away,
and confirm legacy writers cannot bypass the revised rules. Enable HTTPS redirects
and HSTS only after validating proxy forwarding and domain coverage.

## Contributors and development history

Wareman grew from two existing projects: the Django API (`wms-api`) and the
React UI (`wms-ui`). The first implementation commit brings both into this
repository along with the revised inventory foundation. Aarchi Rathore led
Wareman development. Siddharth Upadhyay contributed to the original WMS
application brought into Wareman in the foundation commit.

Claude Code (Claude Opus 5.5) assisted with planning, implementation, testing,
documentation, and review of the original API and UI. Impeccable assisted
with the UI design pass. OpenAI Codex assisted with the revised implementation,
testing, reviews, and publication preparation.

The milestone author dates from December 16–27, 2026 (IST) represent a
reconstructed timeline for the unpublished project history. They do not record
actual daily development activity. Subsequent work uses its actual author date.
Committer timestamps record when the commits were written for publication. The original history and contributor records are retained
in an offline recovery bundle.
