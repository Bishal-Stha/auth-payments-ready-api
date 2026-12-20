"""FastAPI application entrypoint."""

from fastapi import FastAPI

from app.config import get_settings
from app.errors import register_exception_handlers
from app.rate_limit import RateLimitMiddleware, SlidingWindowRateLimiter
from app.routers import admin, auth, orders, services, webhooks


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

    rate_limiter = SlidingWindowRateLimiter(window_seconds=settings.rate_limit_window_seconds)
    app.state.rate_limiter = rate_limiter
    app.add_middleware(RateLimitMiddleware, limiter=rate_limiter)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(services.router)
    app.include_router(orders.router)
    app.include_router(webhooks.router)
    app.include_router(admin.router)
    return app


app = create_app()
