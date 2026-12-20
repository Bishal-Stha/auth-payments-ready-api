"""Shared FastAPI dependencies for database sessions and authorization."""

from collections.abc import Generator

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth import decode_token
from app.database import SessionLocal
from app.errors import APIError
from app.models import User, UserRole

_bearer_scheme = HTTPBearer(auto_error=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session and close it when the request finishes."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate the caller via a Bearer JWT access token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "not_authenticated",
            "Missing or invalid Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_token(credentials.credentials, expected_type="access")
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token",
            "Token subject is invalid",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "inactive_or_missing_user",
            "User account not found or inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Restrict access to users with the admin role."""
    if current_user.role != UserRole.admin:
        raise APIError(
            status.HTTP_403_FORBIDDEN,
            "forbidden",
            "Admin privileges required",
        )
    return current_user
