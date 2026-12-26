"""Operator endpoints added to the real Ultron app: liveness, readiness, version.

They are registered on the FastAPI app that ``create_app`` returns and moved to
the front of the router so that a static-file catch-all inside upstream cannot
shadow them. Everything that leaks detail (the capability matrix, limits and
paths) lives under ``/api/`` so upstream's API-key middleware protects it.
"""

from __future__ import annotations

import importlib.util
import os
import time
from pathlib import Path
from typing import Any

from ultron_unix import __version__, detect, paths

STARTED_AT = time.time()

PUBLIC_ROUTES = ("/healthz", "/readyz", "/robots.txt")


def _state_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write-check"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def readiness(settings: Any) -> tuple[bool, dict[str, Any]]:
    """Cheap checks a load balancer can run: no model call, no auth needed."""
    checks: dict[str, Any] = {
        "state_dir": {"ok": _state_writable(Path(settings.state_dir)),
                      "path": str(settings.state_dir)},
        "frontend": {
            "ok": settings.frontend_dir is not None,
            "path": str(settings.frontend_dir) if settings.frontend_dir else None,
        },
        "api_key": {"ok": bool(settings.api_key) or not settings.exposed},
    }
    # Readiness must not fail because the UI was not built (API-only deployment).
    blocking = checks["state_dir"]["ok"] and checks["api_key"]["ok"]
    return blocking, checks


def _tool(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def platform_report(settings: Any) -> dict[str, Any]:
    """What this deployment can and cannot do — the remote `doctor` output."""
    from ultron_unix import capabilities

    return {
        "version": __version__,
        "python": os.sys.version.split()[0],
        "os": detect.os_name(),
        "machine": detect.machine(),
        "session": detect.session(),
        "headless": True,
        "capabilities": capabilities.matrix(),
        "server": settings.redacted(),
        "paths": {
            "config": str(paths.config_dir()),
            "state": str(settings.state_dir),
            "frontend": str(settings.frontend_dir) if settings.frontend_dir else None,
        },
        "dependencies": {
            name: _tool(name) for name in ("fastapi", "uvicorn", "psutil", "tiktoken")
        },
    }


def install_routes(app: Any, settings: Any) -> list[str]:
    """Attach the host routes and return their paths."""
    added: list[str] = []

    def register(path: str, endpoint: Any) -> None:
        before = len(app.router.routes)
        app.add_api_route(path, endpoint, methods=["GET"], include_in_schema=False)
        new_routes = app.router.routes[before:]
        del app.router.routes[before:]
        # Front of the router: a catch-all registered by upstream must never
        # win over a health check.
        app.router.routes[0:0] = new_routes
        added.append(path)

    def healthz() -> dict[str, Any]:
        return {"status": "ok", "uptime_s": round(time.time() - STARTED_AT)}

    def readyz() -> Any:
        from fastapi.responses import JSONResponse

        ok, checks = readiness(settings)
        payload = {"status": "ready" if ok else "not-ready", "checks": checks}
        return JSONResponse(payload, status_code=200 if ok else 503)

    def robots() -> Any:
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse("User-agent: *\nDisallow: /\n")

    def version() -> dict[str, Any]:
        return {
            "ultron_unix": __version__,
            "python": os.sys.version.split()[0],
            "started_at": round(STARTED_AT),
            "docs_enabled": settings.enable_docs,
        }

    def platform() -> dict[str, Any]:
        return platform_report(settings)

    register("/healthz", healthz)
    register("/readyz", readyz)
    register("/robots.txt", robots)
    register("/api/platform", platform)
    # Guarded by the API key upstream; listed here so it is discoverable.
    register("/api/version", version)
    return added


__all__ = [
    "PUBLIC_ROUTES",
    "STARTED_AT",
    "install_routes",
    "platform_report",
    "readiness",
]
