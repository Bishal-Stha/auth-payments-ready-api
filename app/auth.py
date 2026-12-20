"""Password hashing (Argon2) and JWT access/refresh token helpers.

Passwords are never stored or logged in plaintext. Refresh tokens are stored
only as SHA-256 digests so a database leak cannot be replayed directly.
"""

from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
import jwt
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError
from fastapi import status

from app.config import get_settings
from app.errors import APIError

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a password using Argon2id."""
    return _ph.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    try:
        return _ph.verify(hashed_password, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def hash_token(raw_token: str) -> str:
    """Compute a deterministic SHA-256 hex digest for DB storage of refresh tokens."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive datetimes returned by SQLite back to UTC-aware."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_access_token(user_id: int, role: str) -> str:
    """Create a short-lived signed JWT access token."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_refresh_token(user_id: int) -> tuple[str, datetime]:
    """Create a signed JWT refresh token and return (token, expires_at_utc)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    exp = now + timedelta(days=settings.refresh_token_expire_days)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, exp


def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    """Decode and validate a JWT token, checking signature, expiry, and type."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "type"]},
        )
    except ExpiredSignatureError as exc:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "token_expired",
            "Token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InvalidTokenError as exc:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token",
            "Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if payload.get("type") != expected_type:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token_type",
            f"Expected {expected_type} token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload
