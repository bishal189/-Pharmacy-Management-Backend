# Pharmacy Management Backend

A REST API for running several pharmacy branches: users and roles, a medicine catalog,
batch-level stock, and billing. It is built so that stock and invoices stay correct under
simultaneous sales, retried requests, and failures.

**Main features**

- JWT login with three roles: Super Admin, Branch Admin, and Staff
- Multiple branches; users only reach data of their own branch
- Medicine catalog with categories, plus per-branch batches with quantity and expiry date
- Stock-in, adjustments, and a stock movement log that cannot be edited
- Invoices with several medicines, sold from the earliest-expiring batches first
- OpenAPI documentation and automated tests that run on PostgreSQL

## Contents

- [Technologies](#technologies)
- [Installation and setup](#installation-and-setup)
- [Environment variables and database](#environment-variables-and-database)
- [Migrations](#migrations)
- [Running the application](#running-the-application)
- [Running the tests](#running-the-tests)
- [API documentation](#api-documentation)
- [Roles and permissions](#roles-and-permissions)
- [Design decisions](#design-decisions)
- [Project structure](#project-structure)
- [Known limits](#known-limits)

## Technologies

| Purpose | Technology |
|---|---|
| Language and framework | Python 3.12, Django 5.2 LTS, Django REST Framework |
| Database | PostgreSQL 16 (psycopg 3) |
| Authentication | JWT (`djangorestframework-simplejwt`) |
| API documentation | OpenAPI 3 and Swagger UI (`drf-spectacular`) |
| Tests | pytest, pytest-django |
| Tooling | Docker Compose for PostgreSQL, GitHub Actions |

## Installation and setup

You need Python 3.12 or newer, Git, and Docker with Compose. To use your own PostgreSQL
instead of Docker, see [Without Docker](#without-docker).

Clone the repository and open its folder, then:

```bash
# 1. Create a virtual environment and install the dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

# 2. Create the configuration file
cp .env.example .env

# 3. Start PostgreSQL and wait until it is ready
docker compose up -d --wait

# 4. Create the tables
python manage.py migrate

# 5. Load demo data (optional)
python manage.py seed_demo --password 'Demo-Pass-2026!'

# 6. Start the server
python manage.py runserver
```

Open <http://localhost:8000/api/docs/>.

The values in `.env.example` work for local development. Before using the project anywhere
else, set your own `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD`. Set the database password
before step 3: PostgreSQL only reads it when the database is first created.

`seed_demo` creates two branches with stock and sales, and these users, who all share the
password you chose:

| Username | Role | Branch |
|---|---|---|
| `demo_admin` | Super Admin | All |
| `ktm_admin`, `pkr_admin` | Branch Admin | Kathmandu, Pokhara |
| `ktm_staff`, `pkr_staff` | Staff | Kathmandu, Pokhara |

It only runs while `DJANGO_DEBUG` is on. Without demo data, create the first Super Admin
with `python manage.py createsuperuser`.

## Environment variables and database

Settings are read from `.env`. Real environment variables take precedence.

| Variable | Example | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | long random text | **Required.** Signs tokens and sessions |
| `DJANGO_DEBUG` | `True` | Debug mode. Off if not set |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Host names, separated by commas |
| `DJANGO_TIME_ZONE` | `Asia/Kathmandu` | Decides which day "today" is for expiry. Default `UTC` |
| `TAX_RATE_PERCENT` | `13` | Sales tax, applied after the discount. Default `0` |
| `POSTGRES_DB` | `pharmacy` | **Required.** Database name |
| `POSTGRES_USER` | `pharmacy` | **Required.** Database user |
| `POSTGRES_PASSWORD` | `change-me` | **Required.** Database password |
| `POSTGRES_HOST` | `localhost` | Database host. Default `localhost` |
| `POSTGRES_PORT` | `5433` | Database port. Default `5432` |
| `DB_LOCK_TIMEOUT_MS` | `5000` | Longest wait for a lock before returning 503 |
| `DB_HOST_PORT` | `5433` | Port where Docker publishes PostgreSQL; must match `POSTGRES_PORT` |

Generate a secret key with:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

### Without Docker

Create a user and a database as a PostgreSQL administrator, then set `POSTGRES_HOST` and
`POSTGRES_PORT` in `.env`:

```sql
CREATE ROLE pharmacy LOGIN PASSWORD 'change-me';
CREATE DATABASE pharmacy OWNER pharmacy;
```

The application needs no further privileges. Running the tests does, because they create a
database and simulate deadlocks and tampering. On a development server only:

```sql
ALTER ROLE pharmacy SUPERUSER;
```

## Migrations

```bash
python manage.py migrate                  # apply all migrations
python manage.py showmigrations           # list applied and pending migrations
python manage.py makemigrations           # create migrations after changing models
python manage.py makemigrations --check   # fail if a migration is missing
```

The migrations also install the PostgreSQL triggers described under
[Design decisions](#design-decisions).

## Running the application

```bash
docker compose up -d --wait       # start PostgreSQL
source .venv/bin/activate
python manage.py runserver        # http://localhost:8000
docker compose down               # stop PostgreSQL, keeping its data
```

| URL | Purpose |
|---|---|
| `/api/docs/` | Swagger UI |
| `/api/schema/` | OpenAPI schema |
| `/api/v1/` | Base path of the API |
| `/health/` | Application and database status |
| `/admin/` | Django admin site, for users made with `createsuperuser` or `seed_demo` |

To verify that stock, movements, and invoices agree (read only, exits with 1 on problems):

```bash
python manage.py check_integrity
```

The `Dockerfile` also builds a gunicorn image of the API:
`docker build --target prod -t pharmacy-api .`

## Running the tests

PostgreSQL must be running. The tests use a separate database, created automatically.

```bash
pytest                                # everything
pytest tests/test_billing.py          # one file
pytest -k "concurrent or deadlock"    # tests matching a name
```

| Area | File |
|---|---|
| Authentication and tokens | `tests/test_auth.py` |
| Roles and user management | `tests/test_users.py` |
| Branch-level data access | `tests/test_branches.py` |
| Medicines, categories, batches | `tests/test_medicines.py` |
| Stock and movements | `tests/test_inventory.py` |
| Billing and stock deduction | `tests/test_billing.py` |
| Deadlocks, lock timeouts, corrupted data | `tests/test_integrity.py` |
| Error format and API documentation | `tests/test_api.py` |
| Admin site restrictions | `tests/test_admin.py` |
| Configuration and demo data | `tests/test_setup.py`, `tests/test_seed_demo.py` |

Concurrency tests use real threads and PostgreSQL connections. In addition, every API
response in the suite is checked against the OpenAPI schema and the error format. GitHub
Actions runs everything on each push to `main` and on each pull request.

## API documentation

Open <http://localhost:8000/api/docs/>, then:

1. Call `POST /api/v1/auth/login/` and copy the `access` token.
2. Click **Authorize** and paste it.

| Endpoint (under `/api/v1/`) | Purpose |
|---|---|
| `auth/login/`, `auth/refresh/`, `auth/logout/` | Tokens |
| `auth/me/`, `auth/change-password/` | Own account |
| `users/`, `branches/` | Administration |
| `categories/`, `medicines/` | Catalog |
| `batches/`, `batches/{id}/adjust/` | Stock of each batch, and corrections |
| `inventory/stock-in/` | Receive stock |
| `inventory/low-stock/`, `inventory/expiring-soon/` | Reports |
| `stock-movements/` | Stock history |
| `invoices/` | Sales |

### Example: create a sale

With the demo data loaded and the server running:

```bash
TOKEN=$(curl -s http://localhost:8000/api/v1/auth/login/ \
  -H 'Content-Type: application/json' \
  -d '{"username": "ktm_staff", "password": "Demo-Pass-2026!"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["access"])')

curl -s http://localhost:8000/api/v1/invoices/ \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: example-sale-0001' \
  -d '{"items": [{"medicine": 1, "quantity": 2}, {"medicine": 3, "quantity": 1}]}'
```

Run the second command again: it returns the same invoice, and no more stock is deducted.

### Errors

Every API error has the same body. `errors` is only filled for validation errors.

```json
{
  "code": "insufficient_stock",
  "detail": "Not enough stock: Vitamin C 500mg (requested 50, available 6).",
  "errors": {}
}
```

| Status | Meaning |
|---|---|
| 400 | Invalid input |
| 401 | Missing, invalid, or expired token |
| 403 | Not allowed for this role, or the branch is inactive |
| 404 | Does not exist, or belongs to another branch |
| 409 | Conflict, such as not enough stock or a reused idempotency key |
| 429 | Too many login attempts |
| 503 | Database busy; safe to retry with the same idempotency key |

## Roles and permissions

| Action | Super Admin | Branch Admin | Staff |
|---|---|---|---|
| Manage branches | Yes | View own | View own |
| Manage users | All | Staff of own branch | No |
| Manage medicines and categories | Yes | Yes | View |
| View batches and stock reports | All branches | Own branch | Own branch |
| Add and adjust stock | Any branch | Own branch | No |
| View stock movements | All branches | Own branch | No |
| Create and view invoices | Any branch | Own branch | Own branch |

Branch Admins and Staff belong to exactly one branch; Super Admins belong to none. Records
of other branches return 404, so their existence is not revealed. Role and branch changes
apply at once, even to tokens that were already issued.

## Design decisions

```mermaid
erDiagram
    BRANCH ||--o{ USER : employs
    BRANCH ||--o{ BATCH : stores
    BRANCH ||--o{ INVOICE : issues
    CATEGORY ||--o{ MEDICINE : groups
    MEDICINE ||--o{ BATCH : "stocked as"
    MEDICINE ||--o{ INVOICE_ITEM : "sold as"
    BATCH ||--o{ STOCK_MOVEMENT : logs
    USER ||--o{ STOCK_MOVEMENT : makes
    USER ||--o{ INVOICE : creates
    INVOICE ||--|{ INVOICE_ITEM : contains
    INVOICE_ITEM ||--|{ INVOICE_ITEM_BATCH : "taken from"
    BATCH ||--o{ INVOICE_ITEM_BATCH : supplies
    STOCK_MOVEMENT ||--o| INVOICE_ITEM_BATCH : "recorded by"
```

**Batches.** The catalog (name, category, price) is shared by all branches. Quantity and
expiry date belong to batches, and each batch belongs to one branch. The quantity and expiry
date shown for a medicine come from its unexpired batches.

**Transactions.** A sale writes the invoice, its items, the stock deduction, and the stock
movements in one transaction. If any step fails, nothing is saved.

**Simultaneous sales.** A sale locks its batches with `SELECT ... FOR UPDATE`, always in ID
order, so that two sales cannot deadlock on each other's batches. The second sale of the
last unit waits, sees the new quantity, and gets a 409. Unexpected deadlocks and lock
timeouts are rolled back and return 503.

**Duplicate requests.** Sales, stock-in, and adjustments require an `Idempotency-Key`
header. Repeating a request returns the original result (200) without changing stock.
Reusing a key for a different request returns 409. Keys are unique per user.

**Selling order.** The earliest-expiring batches are sold first, and one invoice line can
use several batches. Expired stock is never sold. A batch can be sold through its expiry date.

**Amounts.** All amounts are decimals calculated by the server, never taken from the client:
`total = subtotal - discount + tax`. Tax is rounded once per invoice, half up, to two
decimals. Each invoice keeps the medicine names, prices, and tax rate of the time of sale.

**Database rules.** PostgreSQL enforces these rules even for code that bypasses the API:

- Quantities and prices cannot be negative, and invoice amounts must add up.
- Batch numbers are unique per branch and medicine; names, codes, and keys are unique.
- Records in use cannot be deleted.
- Triggers block changes to stock movements and invoices.
- When a sale commits, a trigger checks that its items, batches, and movements agree.

**Deleting.** Users, branches, and medicines are deactivated rather than deleted, so that
the history stays complete.

## Project structure

```
apps/
  accounts/    Users, roles, permissions, authentication
  branches/    Branches and branch-level data scoping
  medicines/   Categories and medicines
  inventory/   Batches, stock movements, stock services
  billing/     Invoices, sale service, management commands
  common/      Error format, idempotency, OpenAPI helpers
config/        Settings and URLs
tests/         Automated tests
```

Stock is only changed in `apps/inventory/services.py`, and sales are only created in
`apps/billing/services.py`.

## Known limits

- An access token stays valid for up to 30 minutes after logout. Changing the password or
  deactivating the user revokes it at once.
- Invoices cannot be cancelled or refunded; returns were not part of the requirements.
- The expiry date and cost price of a batch cannot be edited. If one is wrong, adjust the
  batch to 0 and receive the stock under another batch number.
- The login limit (10 per minute per IP address) is counted per server process. Use a shared
  cache when running several.
- The gunicorn image does not serve the static files of the admin site.
