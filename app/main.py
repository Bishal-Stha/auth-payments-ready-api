"""FastAPI application entrypoint."""

from fastapi import FastAPI

from app.config import get_settings
from app.errors import register_exception_handlers
from app.routers import auth, services


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "Production-style FastAPI & PostgreSQL API for local service bookings and orders. "
            "Payments-ready design with NO live payment provider and NO real money."
        ),
    )
    register_exception_handlers(app)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(services.router)
    return app


app = create_app()
