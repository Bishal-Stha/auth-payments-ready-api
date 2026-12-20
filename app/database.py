"""SQLAlchemy 2.x database engine and session management.

Supports PostgreSQL in Docker Compose / production and SQLite for fast
local runs and automated tests via the DATABASE_URL environment variable.
"""

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Shared declarative base for all ORM models."""


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine tuned for either SQLite or PostgreSQL."""
    url = database_url or get_settings().database_url
    connect_args = {"check_same_thread": False} if _is_sqlite(url) else {}
    engine = create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=not _is_sqlite(url),
    )

    if _is_sqlite(url):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, class_=Session, autoflush=False, autocommit=False)
