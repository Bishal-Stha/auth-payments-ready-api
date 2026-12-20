"""Tests for rate limiting, consistent error envelopes, health check, and seed script."""

from sqlalchemy import func, select

from app.config import get_settings
from app.models import Service, User
from app.rate_limit import SlidingWindowRateLimiter
from app import seed as seed_module


def test_auth_rate_limiter_triggers_429_with_retry_after(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AUTH_MAX", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    get_settings.cache_clear()

    r1 = client.post("/auth/login", json={"email": "x@example.com", "password": "wrong"})
    r2 = client.post("/auth/login", json={"email": "x@example.com", "password": "wrong"})
    r3 = client.post("/auth/login", json={"email": "x@example.com", "password": "wrong"})

    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1
    assert r3.json()["error"]["code"] == "rate_limited"


def test_global_rate_limit_and_health_exemption(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_GLOBAL_MAX", "2")
    get_settings.cache_clear()

    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me").status_code == 401
    limited = client.get("/auth/me")
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers

    # /health remains exempt.
    assert client.get("/health").status_code == 200


def test_sliding_window_recovers_after_expiry():
    limiter = SlidingWindowRateLimiter(window_seconds=10)
    assert limiter.allow("k", limit=1, now=100.0) == (True, 0)
    allowed, retry_after = limiter.allow("k", limit=1, now=104.0)
    assert allowed is False
    assert retry_after == 6
    assert limiter.allow("k", limit=1, now=111.0) == (True, 0)
    limiter.reset()
    assert limiter.allow("k", limit=1, now=111.0) == (True, 0)


def test_not_found_route_uses_consistent_error_envelope(client):
    resp = client.get("/does-not-exist")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "not_found"
    assert isinstance(body["error"]["message"], str)


def test_seed_script_is_idempotent(session_factory, monkeypatch):
    monkeypatch.setattr(seed_module, "SessionLocal", session_factory)
    seed_module.seed()
    seed_module.seed()

    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 2
        assert db.scalar(select(func.count()).select_from(Service)) == len(seed_module.DEMO_SERVICES)
