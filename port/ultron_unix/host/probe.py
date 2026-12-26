"""Preflight checks: what would stop this server from working, before it starts.

`ultron-unix server check` prints this table; `server run` runs it first and
refuses to start on any error. Every failed check carries the fix, so a first
deployment on a fresh VPS never ends in a stack trace.
"""

from __future__ import annotations

import importlib.util
import os
import socket
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ultron_unix.host.secrets import safe_mode
from ultron_unix.host.settings import ERROR, WARNING, ServerSettings

OK = "ok"


@dataclass(frozen=True)
class Check:
    """One preflight result."""

    name: str
    severity: str  # ok | warning | error
    detail: str
    fix: str = ""

    @property
    def ok(self) -> bool:
        return self.severity != ERROR


def _module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def port_available(host: str, port: int) -> tuple[bool, str]:
    """Can we bind host:port right now? Returns (available, reason when not)."""
    family = socket.AF_INET6 if ":" in host and host not in ("0.0.0.0",) else socket.AF_INET
    probe = socket.socket(family, socket.SOCK_STREAM)
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe.bind((host, port))
        return True, ""
    except OSError as exc:
        return False, exc.strerror or str(exc)
    finally:
        probe.close()


def state_dir_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        marker = directory / ".probe"
        marker.write_text("ok", encoding="utf-8")
        marker.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def run_checks(settings: ServerSettings) -> list[Check]:
    """Every check, in the order a person would debug them."""
    checks: list[Check] = []

    version = sys.version_info
    checks.append(
        Check(
            "python",
            OK if version >= (3, 11) else ERROR,
            f"{version.major}.{version.minor}.{version.micro}",
            "install Python 3.11 or newer",
        )
    )
    checks.append(
        Check(
            "ultron package",
            OK if _module("ultron") else ERROR,
            "importable" if _module("ultron") else "not importable",
            "pip install -e . from the repository root",
        )
    )
    missing = [name for name in ("fastapi", "uvicorn", "starlette") if not _module(name)]
    checks.append(
        Check(
            "server dependencies",
            OK if not missing else ERROR,
            "fastapi, uvicorn, starlette" if not missing else f"missing: {', '.join(missing)}",
            "pip install 'ultron-unix[server]'",
        )
    )

    checks.append(
        Check(
            "state directory",
            OK if state_dir_writable(Path(settings.state_dir)) else ERROR,
            str(settings.state_dir),
            "create it and give the service user write access "
            "(systemd: StateDirectory=ultron)",
        )
    )

    if settings.api_key:
        detail = f"{len(settings.api_key)} chars, {settings.redacted()['api_key']}"
        severity = OK if len(settings.api_key) >= 24 else WARNING
        checks.append(
            Check("api key", severity, detail, "generate one: ultron-unix server key --write")
        )
        if settings.api_key_file and Path(settings.api_key_file).exists():
            perms_ok = safe_mode(Path(settings.api_key_file))
            checks.append(
                Check(
                    "api key file",
                    OK if perms_ok else ERROR,
                    f"{settings.api_key_file}"
                    + ("" if perms_ok else " (readable by other users)"),
                    f"chmod 600 {settings.api_key_file}",
                )
            )
    else:
        checks.append(
            Check(
                "api key",
                WARNING if not settings.exposed else ERROR,
                "not set",
                "ultron-unix server key --write",
            )
        )

    if settings.tls_cert or settings.tls_key:
        both = bool(settings.tls_cert and settings.tls_key)
        readable = all(
            Path(path).is_file() and os.access(path, os.R_OK)
            for path in (settings.tls_cert, settings.tls_key)
            if path
        )
        checks.append(
            Check(
                "tls files",
                OK if both and readable else ERROR,
                f"{settings.tls_cert} + {settings.tls_key}" if both else "cert or key missing",
                "pass --tls-cert and --tls-key, or terminate TLS at a proxy "
                "and use --trust-proxy",
            )
        )
    else:
        checks.append(
            Check(
                "tls",
                OK if settings.trust_proxy or not settings.exposed else ERROR,
                "terminated at proxy" if settings.trust_proxy else "none",
                "run behind nginx/Caddy with --trust-proxy, or pass "
                "--tls-cert/--tls-key",
            )
        )

    checks.append(
        Check(
            "web ui",
            OK if settings.frontend_dir else WARNING,
            str(settings.frontend_dir) if settings.frontend_dir else "not built (API only)",
            "build the frontend (cd frontend && npm ci && npm run build) or set "
            "ULTRON_SERVER_FRONTEND_DIR",
        )
    )

    available, reason = port_available(settings.host, settings.port)
    checks.append(
        Check(
            "port",
            OK if available else ERROR,
            f"{settings.host}:{settings.port}" + ("" if available else f" ({reason})"),
            "stop the other process or pick another --port",
        )
    )

    for message in settings.errors():
        checks.append(Check("config", ERROR, message, ""))
    for message in settings.warnings():
        checks.append(Check("config", WARNING, message, ""))

    if settings.exposed and not settings.enable_docs:
        checks.append(Check("api docs", OK, "hidden (good: no route map for attackers)"))
    if settings.workers > 1:
        checks.append(
            Check(
                "workers",
                WARNING,
                f"{settings.workers} workers: rate limits are per worker",
                "add limit_req in nginx for a global limit",
            )
        )
    return checks


def failures(checks: list[Check]) -> list[Check]:
    return [check for check in checks if check.severity == ERROR]


def warnings(checks: list[Check]) -> list[Check]:
    return [check for check in checks if check.severity == WARNING]


def as_dict(checks: list[Check]) -> list[dict[str, Any]]:
    return [
        {"name": check.name, "severity": check.severity, "detail": check.detail, "fix": check.fix}
        for check in checks
    ]


def render(checks: list[Check]) -> str:
    width = max(len(check.name) for check in checks) + 2
    marks = {OK: " ok ", WARNING: "warn", ERROR: "FAIL"}
    lines = []
    for check in checks:
        line = f"[{marks[check.severity]}] {check.name:<{width}} {check.detail}"
        lines.append(line)
        if check.fix and check.severity != OK:
            lines.append(f"{'':<8}{'':<{width}} fix: {check.fix}")
    failed, warned = len(failures(checks)), len(warnings(checks))
    summary = f"{len(checks) - failed - warned} ok, {warned} warning(s), {failed} error(s)"
    return "\n".join([*lines, "", summary])


__all__ = [
    "Check",
    "as_dict",
    "failures",
    "port_available",
    "render",
    "run_checks",
    "state_dir_writable",
    "warnings",
]
