"""Apply the hardening layer to the *real* Ultron app, without forking it.

Upstream's ``ultron serve`` builds the FastAPI app (engine, agents, tools,
routes) and then hands it to uvicorn. Rather than reimplement any of that, the
port takes the app object between those two steps and adds:

* the operator routes (``/healthz``, ``/readyz``, ``/api/platform``),
* the browser hardening middleware (headers, request ids, rate limit, body cap),
* static serving of the built web UI with SPA fallback.

The swap is scoped: a context manager patches ``ultron.server.app.create_app``,
and restores it on exit, so importing the port never changes upstream behaviour
for anything else.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterator

from ultron_unix.errors import PlatformError
from ultron_unix.host.middleware import (
    BodyLimit,
    DocsGate,
    RateLimit,
    RequestContext,
    SecurityHeaders,
)
from ultron_unix.host.proxy import ProxyContext, patch_is_local
from ultron_unix.host.routes import install_routes
from ultron_unix.host.security import RateLimiter
from ultron_unix.host.static import SpaFallback, install_assets

logger = logging.getLogger("ultron_unix.host")


class ServerError(PlatformError):
    """The hosted server cannot start; the message says what to install or change."""


def install(app: Any, settings: Any) -> list[str]:
    """Add routes, static serving and middleware to an already-built FastAPI app."""
    try:
        from fastapi import FastAPI  # noqa: F401
    except ImportError as exc:  # pragma: no cover - server extra
        raise ServerError(
            "the server extra is not installed: pip install 'ultron-unix[server]'"
        ) from exc

    routes = install_routes(app, settings)
    install_assets(app, settings)

    # Starlette runs user middleware in reverse of the order it is added, so the
    # last one added ends up outermost. Read inside-out:
    #   docs gate -> body cap -> rate limit -> SPA files -> request id -> headers
    app.add_middleware(DocsGate, enabled=settings.enable_docs)
    app.add_middleware(BodyLimit, max_bytes=settings.max_body_mb * 1024 * 1024)
    app.add_middleware(
        RateLimit,
        limiter=RateLimiter(settings.rate_limit_rps, settings.rate_burst),
        trust_proxy=settings.trust_proxy,
        trusted_proxies=settings.trusted_proxies,
    )
    if settings.frontend_dir:
        # Outside the rate limiter: a cache-busting UI load must not 429 itself.
        app.add_middleware(SpaFallback, dist=settings.frontend_dir)
    app.add_middleware(RequestContext, access_log=settings.access_log)
    # Outside the logging and rate limiting above it: both need the resolved
    # client, and upstream's localhost guard below it needs the trust verdict.
    app.add_middleware(
        ProxyContext,
        trust_proxy=settings.trust_proxy,
        trusted_proxies=settings.trusted_proxies,
    )
    app.add_middleware(
        SecurityHeaders, tls_enabled=settings.tls_enabled, trust_proxy=settings.trust_proxy
    )
    logger.info(
        "hardening installed: %s routes, ui=%s, rate=%.0f/s, body=%dMB",
        len(routes),
        settings.frontend_dir or "none",
        settings.rate_limit_rps,
        settings.max_body_mb,
    )
    return routes


@contextmanager
def patched_app_factory(settings: Any) -> Iterator[None]:
    """Wrap ``ultron.server.app.create_app`` for the duration of the block."""
    try:
        from ultron.server import app as app_module
    except ImportError as exc:
        raise ServerError(
            "the Ultron package is not importable from this environment "
            f"({exc}): install the repository first (pip install -e . from the repo root)"
        ) from exc

    original = getattr(app_module, "create_app", None)
    if original is None:  # pragma: no cover - upstream rename
        raise ServerError("ultron.server.app.create_app is missing; is this a matching Ultron?")

    def create_app(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("api_key", settings.api_key)
        if settings.allowed_origins:
            kwargs.setdefault("cors_origins", list(settings.allowed_origins))
        app = original(*args, **kwargs)
        install(app, settings)
        return app

    app_module.create_app = create_app
    restore_is_local = lambda: None  # noqa: E731 - placeholder until phone_link loads
    try:
        try:
            from ultron import phone_link

            _patched, restore_is_local = patch_is_local(phone_link, settings.trust_proxy)
        except ImportError:  # pragma: no cover - upstream rename
            logger.debug("ultron.phone_link is missing; the first-party guard is upstream's")
        yield
    finally:
        restore_is_local()
        app_module.create_app = original


def app_summary(app: Any, settings: Any) -> dict[str, Any]:
    """What got installed, for `server check` and the startup banner."""
    routes = sorted({getattr(route, "path", "") for route in app.router.routes if route.path})
    return {
        "routes": len(routes),
        "host_routes": [path for path in routes if path in
                        ("/healthz", "/readyz", "/robots.txt", "/api/platform", "/api/version")],
        "middleware": [cls.cls.__name__ for cls in app.user_middleware],  # type: ignore[attr-defined]
        "frontend": str(settings.frontend_dir) if settings.frontend_dir else None,
    }


__all__ = [
    "ServerError",
    "app_summary",
    "install",
    "patched_app_factory",
]
