"""Shared pytest fixtures using an isolated SQLite database per test."""

from collections.abc import Generator
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.auth import hash_password
from app.config import get_settings
from app.database import Base, create_db_engine
from app.deps import get_db
from app.main import create_app
from app.models import User, UserRole


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    db_file = tmp_path / "test.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-jwt-secret-not-real-at-least-32-bytes")
    monkeypatch.setenv("WEBHOOK_SECRET", "test-only-webhook-secret-not-real")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_GLOBAL_MAX", "200")
    monkeypatch.setenv("RATE_LIMIT_AUTH_MAX", "50")
    get_settings.cache_clear()

    engine = create_db_engine(db_url)
    TestingSessionLocal = sessionmaker(bind=engine, class_=Session, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield {
            "client": client,
            "app": app,
            "session_factory": TestingSessionLocal,
            "engine": engine,
            "db_url": db_url,
        }

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(test_env: dict) -> TestClient:
    return test_env["client"]


@pytest.fixture()
def session_factory(test_env: dict):
    return test_env["session_factory"]


@pytest.fixture()
def create_user(session_factory):
    def _create_user(
        email: str,
        password: str = "StrongPass123!",
        role: UserRole = UserRole.user,
        is_active: bool = True,
    ) -> User:
        with session_factory() as db:
            user = User(
                email=email.lower(),
                hashed_password=hash_password(password),
                role=role,
                is_active=is_active,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            return user

    return _create_user


@pytest.fixture()
def login_tokens(client: TestClient):
    def _login(email: str, password: str = "StrongPass123!") -> dict:
        resp = client.post("/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, resp.text
        return resp.json()

    return _login


@pytest.fixture()
def auth_headers():
    def _headers(access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}"}

    return _headers
