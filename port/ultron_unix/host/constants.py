"""Small shared constants (kept apart so settings and static can both use them)."""

from __future__ import annotations

ENV_PREFIX = "ULTRON_SERVER_"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
LOG_LEVELS = ("critical", "error", "warning", "info", "debug", "trace")

# URL prefixes that belong to the API, never to the single-page app.
RESERVED_PATHS = (
    "/v1/",
    "/api/",
    "/health",
    "/ready",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi",
    "/ws",
    "/assets/",
)

ERROR = "error"
WARNING = "warning"

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "ENV_PREFIX",
    "ERROR",
    "LOG_LEVELS",
    "RESERVED_PATHS",
    "WARNING",
]
