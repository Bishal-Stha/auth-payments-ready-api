"""Single-instance in-memory sliding-window rate limiter middleware.

Applies a strict limit to credential endpoints (/auth/login, /auth/register)
and a looser global limit elsewhere (/health is exempted). Because counters
live in process memory, this limiter does NOT share state across multiple
replicas or workers. Use Redis or an API gateway for distributed deployments.
"""

from collections import deque
import math
from threading import Lock
import time

from fastapi import status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.config import get_settings
from app.errors import error_response

_AUTH_PATHS = frozenset({"/auth/login", "/auth/register"})
_EXEMPT_PATHS = frozenset({"/health", "/openapi.json", "/docs", "/redoc"})


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window counter."""

    def __init__(self, window_seconds: int = 60) -> None:
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = Lock()

    def allow(self, key: str, limit: int, now: float | None = None) -> tuple[bool, int]:
        """Record a request for key. Returns (allowed, retry_after_seconds)."""
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds

        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(self.window_seconds - (current - bucket[0])))
                return False, retry_after

            bucket.append(current)
            return True, 0

    def reset(self) -> None:
        """Clear all recorded request timestamps."""
        with self._lock:
            self._hits.clear()


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """FastAPI/Starlette middleware enforcing sliding-window rate limits."""

    def __init__(self, app, limiter: SlidingWindowRateLimiter) -> None:
        super().__init__(app)
        self.limiter = limiter

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        if path in _EXEMPT_PATHS:
            return await call_next(request)

        settings = get_settings()
        self.limiter.window_seconds = settings.rate_limit_window_seconds
        client = _client_key(request)

        if path in _AUTH_PATHS:
            bucket_key = f"auth:{client}:{path}"
            limit = settings.rate_limit_auth_max
        else:
            bucket_key = f"global:{client}"
            limit = settings.rate_limit_global_max

        allowed, retry_after = self.limiter.allow(bucket_key, limit)
        if not allowed:
            return error_response(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "rate_limited",
                "Too many requests. Please slow down and try again.",
                headers={"Retry-After": str(retry_after)},
            )

        return await call_next(request)
