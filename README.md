# Pharmacy Management Backend

A REST API for managing pharmacy branches, users and roles, medicines, inventory, and
billing. Users are Super Admins, Branch Admins, or Staff, and only access data of their
own branch (Super Admins access all branches).

## Technologies

- Python 3.12, Django 5.2, Django REST Framework
- PostgreSQL 16 (in Docker)
- JWT authentication
- Swagger/OpenAPI
- pytest

## Installation

Requires Python 3.12+ and Docker with Compose. Run these in the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Environment variables and database

Settings are read from `.env`. The example values work for local development.

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Secret key; change it outside local development |
| `DJANGO_DEBUG` | Debug mode (`True` or `False`) |
| `DJANGO_ALLOWED_HOSTS` | Allowed host names, separated by commas |
| `DJANGO_TIME_ZONE` | Time zone used for expiry dates |
| `TAX_RATE_PERCENT` | Sales tax percentage |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Database name and login |
| `POSTGRES_HOST`, `POSTGRES_PORT` | Database address |
| `DB_HOST_PORT` | PostgreSQL port on your machine; must match `POSTGRES_PORT` |
| `DB_LOCK_TIMEOUT_MS` | Longest wait for a database lock, in milliseconds |

Start PostgreSQL:

```bash
docker compose up -d --wait
```

## Migrations

```bash
python manage.py migrate
```

## Run the application

```bash
python manage.py createsuperuser   # create the first Super Admin
python manage.py runserver
```

Optionally, load demo branches, users, stock, and sales:

```bash
python manage.py seed_demo --password 'Demo-Pass-2026!'
```

## Run the tests

```bash
pip install -r requirements-dev.txt
pytest
```

## API documentation

With the server running, open Swagger at <http://localhost:8000/api/docs/>. Call
`POST /api/v1/auth/login/`, copy the `access` token, click **Authorize**, and paste it.

Requests that add stock, adjust stock, or create invoices need an `Idempotency-Key` header
with a unique value of 8 to 64 letters, digits, hyphens, or underscores.
