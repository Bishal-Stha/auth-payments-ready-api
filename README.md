# Auth & Payments-Ready API

A production-style FastAPI backend for a local-business service booking and orders app. It covers Argon2 password hashing, JWT access/refresh token rotation, role-based access control (RBAC), ownership isolation, idempotent order creation, HMAC-signed payment webhooks, rate limiting, and Alembic migrations.

> **Payments-ready note:** This project does **not** connect to a live payment provider and processes **no real money**. Orders and signed webhooks model the real integration boundaries (server-side pricing, `Idempotency-Key`, HMAC verification, and replay-safe event storage) so a provider like Stripe can be plugged in later.

## Endpoints

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/health` | Public | Liveness check (exempt from rate limits) |
| `POST` | `/auth/register` | Public | Create a new user account (`role=user`) |
| `POST` | `/auth/login` | Public | Verify credentials and return access + refresh tokens |
| `POST` | `/auth/refresh` | Refresh token | Rotate refresh token and issue a fresh token pair |
| `POST` | `/auth/logout` | Refresh token | Revoke a refresh token |
| `GET` | `/auth/me` | Bearer JWT | Return the authenticated user's profile |
| `POST` | `/services` | Bearer JWT | Create a service owned by the caller |
| `GET` | `/services` | Bearer JWT | List own services (admin sees all) with `limit`, `offset`, `search` |
| `GET` | `/services/{id}` | Bearer JWT | Get own service (cross-user returns `404`; admin bypasses) |
| `PATCH` | `/services/{id}` | Bearer JWT | Update own service (cross-user returns `404`; admin bypasses) |
| `DELETE` | `/services/{id}` | Bearer JWT | Delete own service (`409` if it has orders; admin bypasses) |
| `POST` | `/orders` | Bearer JWT | Create an order using required `Idempotency-Key` header |
| `GET` | `/orders` | Bearer JWT | List own orders (admin sees all) with pagination |
| `GET` | `/orders/{id}` | Bearer JWT | Get own order (cross-user returns `404`; admin bypasses) |
| `POST` | `/webhooks/payments` | HMAC-SHA256 | Verify `X-Webhook-Signature` and transition `pending -> paid/failed/cancelled` |
| `GET` | `/admin/users` | Admin JWT | List all users (paginated) |
| `GET` | `/admin/orders` | Admin JWT | List all orders (paginated) |

All errors use the same JSON shape:

```json
{"error": {"code": "service_not_found", "message": "Service not found"}}
```

## How Auth Works

1. `POST /auth/register` hashes passwords with **Argon2id** (`argon2-cffi`).
2. `POST /auth/login` returns a short-lived **access JWT** (15 min) and a **refresh JWT** (7 days). Only the SHA-256 hash of the refresh token is stored in the database.
3. `POST /auth/refresh` revokes the submitted refresh token and issues a new pair (rotation). Presenting an already-revoked token returns `401 token_revoked` and revokes remaining active tokens for that user.
4. `POST /auth/logout` marks the refresh token revoked in the database so it cannot be refreshed again.

Cross-user reads/edits/deletes on `/services/{id}` and `/orders/{id}` intentionally return **`404`** instead of `403` to avoid confirming that another user's resource ID exists.

## Run Locally (SQLite)

```bash
cp .env.example .env
pip install -r requirements.txt
alembic upgrade head
python -m app.seed   # optional: fake demo accounts + sample services
uvicorn app.main:app --reload
```

Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs`.

Replace the placeholder values in `.env.example` before running outside local development. Demo accounts created by `app/seed.py` are strictly for local testing (`admin@example.com` and `demo@example.com`).

## Run with Docker Compose (PostgreSQL)

```bash
cp .env.example .env
docker compose up --build
```

`docker-compose.yml` starts PostgreSQL (`postgres:16-alpine`) with a healthcheck and named volume, waits until the database is healthy, runs `alembic upgrade head`, and starts the API on port `8000`.

## Deploy to Render or Railway

- **Render (`render.yaml`):** Create a new Blueprint from this repository. Render provisions the `auth-payments-db` PostgreSQL database, wires `DATABASE_URL`, generates `JWT_SECRET_KEY` and `WEBHOOK_SECRET`, runs `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`, and checks `/health`.
- **Railway (`railway.toml`):** Create a new project from this repository and attach a PostgreSQL service. Set `DATABASE_URL`, `JWT_SECRET_KEY`, and `WEBHOOK_SECRET` in the service variables; `railway.toml` builds from `Dockerfile`, runs `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`, and checks `/health`.

## Tests & Coverage

Run the test suite with:

```bash
pytest --cov=app --cov-report=term-missing
```

Latest measured run:

- **33 passed** in 4.79s
- **95% total coverage** across `app/`
- **Database note:** Automated tests run against isolated temporary **SQLite** databases for speed; `docker-compose.yml` targets **PostgreSQL**. `alembic upgrade head` -> `downgrade base` -> `upgrade head` and `docker compose config` have both been verified.

## Known Limits

- **Single-instance rate limiting:** The sliding-window rate limiter stores counters in process memory (strict limit on `/auth/login` and `/auth/register`, looser limit globally, `/health` exempt). It does not share state across multiple workers or replicas—use Redis or an API gateway in multi-instance deployments.
- **No live payment provider:** Payment webhooks are verified with HMAC-SHA256 against `WEBHOOK_SECRET` and deduplicated in `webhook_events`, but no external payment gateway is wired up.
- **No email verification or password reset flow:** Kept intentionally out of scope for this focused backend template.
