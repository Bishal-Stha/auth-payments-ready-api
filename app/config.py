"""Environment-based application configuration.

Uses safe placeholder defaults for local development only.
Real deployments must supply strong secrets via environment variables.
"""

from dataclasses import dataclass
from functools import lru_cache
import os

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    app_name: str = "Service Booking & Orders API"
    env: str = "development"
    log_level: str = "INFO"

    # SQLite default for easy local runs; PostgreSQL is used in Docker Compose.
    database_url: str = "sqlite:///./dev.db"

    # Placeholder dev defaults (>= 32 bytes for HS256); always override in prod.
    jwt_secret_key: str = "dev-only-jwt-secret-change-in-production-not-real-01"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

    # Payments-ready webhook HMAC signing secret (no live payment provider).
    webhook_secret: str = "dev-only-webhook-secret-change-in-production-01"

    # In-memory sliding-window rate limits (single-instance only).
    rate_limit_window_seconds: int = 60
    rate_limit_global_max: int = 120
    rate_limit_auth_max: int = 10

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            app_name=os.getenv("APP_NAME", cls.app_name),
            env=os.getenv("ENV", cls.env),
            log_level=os.getenv("LOG_LEVEL", cls.log_level),
            database_url=os.getenv("DATABASE_URL", cls.database_url),
            jwt_secret_key=os.getenv("JWT_SECRET_KEY", cls.jwt_secret_key),
            jwt_algorithm=os.getenv("JWT_ALGORITHM", cls.jwt_algorithm),
            access_token_expire_minutes=int(
                os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(cls.access_token_expire_minutes))
            ),
            refresh_token_expire_days=int(
                os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", str(cls.refresh_token_expire_days))
            ),
            webhook_secret=os.getenv("WEBHOOK_SECRET", cls.webhook_secret),
            rate_limit_window_seconds=int(
                os.getenv("RATE_LIMIT_WINDOW_SECONDS", str(cls.rate_limit_window_seconds))
            ),
            rate_limit_global_max=int(
                os.getenv("RATE_LIMIT_GLOBAL_MAX", str(cls.rate_limit_global_max))
            ),
            rate_limit_auth_max=int(
                os.getenv("RATE_LIMIT_AUTH_MAX", str(cls.rate_limit_auth_max))
            ),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings loaded from environment variables."""
    return Settings.from_env()
