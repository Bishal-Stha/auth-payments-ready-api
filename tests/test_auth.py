"""Tests for Argon2 password hashing, JWT validation, refresh rotation, and logout."""

from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy import select

from app.auth import hash_token
from app.config import get_settings
from app.models import RefreshToken, User


def test_register_login_and_me(client, auth_headers):
    reg = client.post(
        "/auth/register",
        json={"email": "  Alice@Example.com ", "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201
    data = reg.json()
    assert data["email"] == "alice@example.com"
    assert data["role"] == "user"
    assert "hashed_password" not in data
    assert "password" not in data

    login = client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    tokens = login.json()
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] == 900

    me = client.get("/auth/me", headers=auth_headers(tokens["access_token"]))
    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"


def test_password_stored_as_argon2_hash(client, session_factory):
    raw_password = "SuperSecretValue123!"
    resp = client.post("/auth/register", json={"email": "hash@example.com", "password": raw_password})
    assert resp.status_code == 201

    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "hash@example.com"))
        assert user is not None
        assert user.hashed_password != raw_password
        assert user.hashed_password.startswith("$argon2")


def test_wrong_password_rejected(client, create_user):
    create_user("bob@example.com", "CorrectHorse123!")
    resp = client.post("/auth/login", json={"email": "bob@example.com", "password": "wrong"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"


def test_duplicate_email_rejected(client):
    r1 = client.post("/auth/register", json={"email": "dup@example.com", "password": "Password123!"})
    assert r1.status_code == 201
    r2 = client.post("/auth/register", json={"email": "DUP@example.com", "password": "Password123!"})
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "email_already_exists"


def test_expired_jwt_rejected(client, create_user, auth_headers):
    user = create_user("exp@example.com")
    settings = get_settings()
    expired_payload = {
        "sub": str(user.id),
        "role": user.role.value,
        "type": "access",
        "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
        "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
    }
    expired_token = jwt.encode(
        expired_payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )
    resp = client.get("/auth/me", headers=auth_headers(expired_token))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "token_expired"


def test_tampered_jwt_rejected(client, create_user, login_tokens, auth_headers):
    create_user("tamp@example.com")
    access = login_tokens("tamp@example.com")["access_token"]
    tampered = access[:-4] + ("AAAA" if not access.endswith("AAAA") else "BBBB")
    resp = client.get("/auth/me", headers=auth_headers(tampered))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_token"


def test_refresh_token_cannot_be_used_as_access_token(client, create_user, login_tokens, auth_headers):
    create_user("type@example.com")
    refresh_token = login_tokens("type@example.com")["refresh_token"]
    resp = client.get("/auth/me", headers=auth_headers(refresh_token))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_token_type"


def test_missing_auth_header_rejected(client):
    resp = client.get("/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "not_authenticated"


def test_inactive_user_rejected_on_login_and_me(client, create_user, login_tokens, auth_headers, session_factory):
    user = create_user("inactive@example.com", is_active=False)
    login = client.post("/auth/login", json={"email": "inactive@example.com", "password": "StrongPass123!"})
    assert login.status_code == 401
    assert login.json()["error"]["code"] == "inactive_user"

    # Activate, log in, then deactivate to confirm /auth/me also blocks.
    with session_factory() as db:
        db_user = db.get(User, user.id)
        db_user.is_active = True
        db.commit()

    access = login_tokens("inactive@example.com")["access_token"]
    with session_factory() as db:
        db_user = db.get(User, user.id)
        db_user.is_active = False
        db.commit()

    me = client.get("/auth/me", headers=auth_headers(access))
    assert me.status_code == 401
    assert me.json()["error"]["code"] == "inactive_or_missing_user"


def test_refresh_rotation_and_revoked_reuse_rejected(client, create_user, login_tokens):
    create_user("rot@example.com")
    first = login_tokens("rot@example.com")
    old_refresh = first["refresh_token"]

    rotated = client.post("/auth/refresh", json={"refresh_token": old_refresh})
    assert rotated.status_code == 200
    second = rotated.json()
    assert second["refresh_token"] != old_refresh

    # Reusing the rotated (now revoked) token must fail AND revoke the newer token.
    reuse = client.post("/auth/refresh", json={"refresh_token": old_refresh})
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "token_revoked"

    after_reuse = client.post("/auth/refresh", json={"refresh_token": second["refresh_token"]})
    assert after_reuse.status_code == 401
    assert after_reuse.json()["error"]["code"] == "token_revoked"


def test_logout_revokes_refresh_token(client, create_user, login_tokens):
    create_user("out@example.com")
    refresh_token = login_tokens("out@example.com")["refresh_token"]

    logout = client.post("/auth/logout", json={"refresh_token": refresh_token})
    assert logout.status_code == 200

    refresh = client.post("/auth/refresh", json={"refresh_token": refresh_token})
    assert refresh.status_code == 401
    assert refresh.json()["error"]["code"] == "token_revoked"


def test_unknown_refresh_token_rejected(client, create_user, session_factory):
    user = create_user("unk@example.com")
    settings = get_settings()
    forged_valid_shape = jwt.encode(
        {
            "sub": str(user.id),
            "type": "refresh",
            "exp": int((datetime.now(timezone.utc) + timedelta(days=1)).timestamp()),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    resp = client.post("/auth/refresh", json={"refresh_token": forged_valid_shape})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_refresh_token"

    with session_factory() as db:
        assert db.scalar(select(RefreshToken)) is None


def test_refresh_token_stored_hashed_in_db(client, create_user, login_tokens, session_factory):
    create_user("stored@example.com")
    refresh_token = login_tokens("stored@example.com")["refresh_token"]

    with session_factory() as db:
        row = db.scalar(select(RefreshToken))
        assert row is not None
        assert row.token_hash != refresh_token
        assert row.token_hash == hash_token(refresh_token)


def test_register_validation_error_format(client):
    resp = client.post("/auth/register", json={"email": "not-an-email", "password": "short"})
    assert resp.status_code == 422
    body = resp.json()
    assert "error" in body
    assert body["error"]["code"] == "validation_error"
    assert isinstance(body["error"]["message"], str)
