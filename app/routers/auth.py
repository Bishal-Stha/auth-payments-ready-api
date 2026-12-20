"""Authentication routes: register, login, refresh rotation, logout, and me."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import (
    create_access_token,
    create_refresh_token,
    decode_token,
    ensure_utc,
    hash_password,
    hash_token,
    verify_password,
)
from app.config import get_settings
from app.deps import get_current_user, get_db
from app.errors import APIError
from app.models import RefreshToken, User, UserRole
from app.schemas import (
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    TokenPairResponse,
    UserResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_token_pair(db: Session, user: User) -> TokenPairResponse:
    settings = get_settings()
    access_token = create_access_token(user.id, user.role.value)
    refresh_token, expires_at = create_refresh_token(user.id)
    db.add(
        RefreshToken(
            token_hash=hash_token(refresh_token),
            user_id=user.id,
            expires_at=expires_at,
            revoked=False,
        )
    )
    db.commit()
    return TokenPairResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> User:
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise APIError(
            status.HTTP_409_CONFLICT,
            "email_already_exists",
            "An account with this email already exists",
        )

    user = User(
        email=payload.email,
        hashed_password=hash_password(payload.password),
        role=UserRole.user,
        is_active=True,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise APIError(
            status.HTTP_409_CONFLICT,
            "email_already_exists",
            "An account with this email already exists",
        ) from exc
    db.refresh(user)
    return user


@router.post("/login", response_model=TokenPairResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenPairResponse:
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_credentials",
            "Invalid email or password",
        )
    if not user.is_active:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "inactive_user",
            "Account is disabled",
        )
    return _issue_token_pair(db, user)


@router.post("/refresh", response_model=TokenPairResponse)
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)) -> TokenPairResponse:
    decoded = decode_token(payload.refresh_token, expected_type="refresh")
    try:
        user_id = int(decoded["sub"])
    except (KeyError, ValueError) as exc:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token",
            "Token subject is invalid",
        ) from exc

    token_hash = hash_token(payload.refresh_token)
    stored = db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.user_id == user_id,
        )
    )
    if stored is None:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_refresh_token",
            "Refresh token is not recognized",
        )

    if stored.revoked:
        # Possible token replay: revoke all remaining tokens for this user.
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked.is_(False))
            .values(revoked=True)
        )
        db.commit()
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "token_revoked",
            "Refresh token has been revoked",
        )

    if ensure_utc(stored.expires_at) <= datetime.now(timezone.utc):
        stored.revoked = True
        db.commit()
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "token_expired",
            "Refresh token has expired",
        )

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise APIError(
            status.HTTP_401_UNAUTHORIZED,
            "inactive_or_missing_user",
            "User account not found or inactive",
        )

    # Rotate: revoke the old refresh token and issue a fresh pair.
    stored.revoked = True
    return _issue_token_pair(db, user)


@router.post("/logout", response_model=MessageResponse)
def logout(payload: LogoutRequest, db: Session = Depends(get_db)) -> MessageResponse:
    token_hash = hash_token(payload.refresh_token)
    stored = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    if stored is not None and not stored.revoked:
        stored.revoked = True
        db.commit()
    return MessageResponse(message="Logged out successfully")


@router.get("/me", response_model=UserResponse)
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user
