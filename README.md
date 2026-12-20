# Auth & Payments-Ready API

A production-style FastAPI + PostgreSQL API for a local-business service booking and orders backend. Built with Argon2 password hashing, JWT access/refresh token rotation, RBAC, ownership isolation, idempotent order creation, HMAC-signed webhooks, and rate limiting.

> **Important:** This is a **payments-ready** design. There is **no live payment provider** connected and **no real money** is processed.

## Status

Scaffolded configuration, dependencies, and environment template. Building incrementally:

- [x] Project scaffold & environment config
- [x] Database, SQLAlchemy models, Alembic migrations, and error format
- [x] Argon2 + JWT auth with refresh rotation and logout revocation
- [x] Services CRUD with pagination, search, RBAC, and ownership isolation
- [x] Orders with idempotency keys, signed webhooks, and admin endpoints
- [x] Rate limiting, seed script, Dockerfile, and Docker Compose
- [x] Automated tests and coverage report (33 passing, 95% coverage)
