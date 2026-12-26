"""Starting the hosted server: bind policy, uvicorn options, process lifecycle.

Upstream ends ``ultron serve`` with ``from ultron.server.daemon import
run_server`` and calls it with only host/port/log-level. That is the seam this
module patches to add TLS, proxy awareness, timeouts and connection limits —
and to keep upstream's daemon-state recording intact.
"""

from __future__ import annotations

import logging
import os
import signal
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ultron_unix import __version__, detect
from ultron_unix.errors import PlatformError
from ultron_unix.host.hardening import ServerError, patched_app_factory
from ultron_unix.host.settings import ServerSettings, is_wildcard

logger = logging.getLogger("ultron_unix.host")


def uvicorn_kwargs(settings: ServerSettings) -> dict[str, Any]:
    """uvicorn.Config arguments implied by the settings (no app, no socket)."""
    options: dict[str, Any] = {
        "host": settings.host,
        "port": settings.port,
        "log_level": settings.log_level.lower(),
        "access_log": False,  # we log one structured line per request ourselves
        "server_header": False,
        "date_header": False,
        # The port resolves forwarded headers itself (ultron_unix.host.proxy) so
        # that the socket peer is still known when trust is decided. Letting
        # uvicorn rewrite scope["client"] first would erase that fact.
        "proxy_headers": False,
        "timeout_graceful_shutdown": settings.shutdown_timeout,
        "timeout_keep_alive": settings.keep_alive,
        "limit_concurrency": settings.limit_concurrency,
        "backlog": 2048,
        "reload": False,
    }
    # Belt and braces: nothing in uvicorn may act on X-Forwarded-* either way.
    options["forwarded_allow_ips"] = ""
    if settings.tls_enabled:
        options["ssl_certfile"] = str(settings.tls_cert)
        options["ssl_keyfile"] = str(settings.tls_key)
        options["ssl_version"] = 17  # TLSv1_2 or later (ssl.PROTOCOL_TLS_SERVER is 17)
    return options


def banner(settings: ServerSettings) -> str:
    """The startup summary, with the secret replaced by its fingerprint."""
    info = settings.redacted()
    tls = {"self": "TLS here", "proxy": "TLS at proxy", "none": "no TLS"}[str(info["tls"])]
    lines = [
        f"Ultron server {__version__} ({detect.os_name()}/{detect.machine()})",
        f"  listening : {info['host']}:{info['port']}  ({tls})",
        f"  ui        : {info['frontend_dir'] or 'API only'}",
        f"  api key   : {info['api_key']}",
        f"  limits    : {info['rate_limit_rps']:g} req/s, burst {info['rate_burst']}, "
        f"body {info['max_body_mb']}MB",
        f"  docs      : {'enabled' if info['docs'] else 'disabled'}",
    ]
    if settings.exposed and is_wildcard(settings.host):
        lines.append("  exposed on every interface: put this behind your TLS proxy")
    return "\n".join(lines)


@contextmanager
def patched_runner(settings: ServerSettings) -> Iterator[None]:
    """Replace upstream's ``run_server`` with the configured uvicorn runner."""
    try:
        from ultron.server import daemon as daemon_module
    except ImportError as exc:  # pragma: no cover - upstream rename
        raise ServerError("ultron.server.daemon is missing; is this a matching Ultron?") from exc

    original = daemon_module.run_server
    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover - server extra
        raise ServerError(
            "uvicorn is not installed: pip install 'ultron-unix[server]'"
        ) from exc

    def run_server(app: Any, *, host: str, port: int, log_level: str = "info") -> None:
        options = uvicorn_kwargs(settings)
        options.update(host=host, port=port, log_level=log_level)
        config = uvicorn.Config(app, **options)
        # Reuse upstream's DaemonServer so its state file (used by `ultron ps`,
        # `ultron stop` and the GUI) keeps working.
        server_class = getattr(daemon_module, "DaemonServer", uvicorn.Server)
        server = server_class(config)
        install_signal_handlers(server)
        logger.info("uvicorn starting with %s", {
            key: value for key, value in options.items()
            if key in {"host", "port", "proxy_headers", "timeout_graceful_shutdown"}
        })
        server.run()

    daemon_module.run_server = run_server
    try:
        yield
    finally:
        daemon_module.run_server = original


def install_signal_handlers(server: Any) -> None:
    """Make SIGTERM a graceful shutdown (systemd's default stop signal)."""

    def handle(signum: int, _frame: Any) -> None:
        logger.info("received %s, shutting down gracefully", signal.Signals(signum).name)
        server.should_exit = True

    for signame in ("SIGTERM", "SIGINT"):
        if hasattr(signal, signame):
            try:
                signal.signal(getattr(signal, signame), handle)
            except (ValueError, OSError):  # not on the main thread
                pass


def write_pid(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()), encoding="utf-8")


def clear_pid(path: Path) -> None:
    path.unlink(missing_ok=True)


def _upstream_argv(settings: ServerSettings) -> list[str]:
    argv = ["serve", "--host", settings.host, "--port", str(settings.port)]
    if settings.engine:
        argv += ["--engine", settings.engine]
    if settings.model:
        argv += ["--model", settings.model]
    return argv


def prepare_environment(settings: ServerSettings) -> dict[str, str]:
    """Environment the upstream app reads. Applied to this process and returned."""
    updates = {
        # Upstream's own AuthMiddleware, WebSocket handshake and bind-safety
        # check all read this; keeping it in sync is what makes the key real.
        "OPENJARVIS_API_KEY": settings.api_key,
        "ULTRON_UNIX_SERVER": "1",
        "ULTRON_UNIX_HEADLESS": "1",
    }
    for key, value in updates.items():
        if value:
            os.environ[key] = value
    return updates


def serve(settings: ServerSettings) -> int:
    """Validate, patch, and hand over to upstream `ultron serve`. Returns an exit code."""
    settings.require_valid()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    prepare_environment(settings)
    from ultron_unix import activation

    swapped = activation.activate()
    logger.info("ported platform modules active: %s", ", ".join(swapped) or "upstream")
    print(banner(settings))

    pid_path = Path(settings.pid_file) if settings.pid_file else None
    if pid_path:
        write_pid(pid_path)

    from ultron.cli import cli as ultron_cli

    argv = _upstream_argv(settings)
    exit_code = 0
    try:
        with patched_app_factory(settings), patched_runner(settings):
            ultron_cli.main(args=argv, standalone_mode=False, prog_name="ultron")
    except SystemExit as exc:  # upstream calls sys.exit for a hostile bind
        exit_code = int(exc.code or 0)
    except KeyboardInterrupt:  # pragma: no cover - interactive stop
        exit_code = 130
    except RuntimeError as exc:
        # Upstream keeps one daemon registration per user (``ultron ps``); a
        # second server would otherwise die mid-start with a bare traceback.
        if "already registered" in str(exc):
            logger.error(
                "another Ultron server is already registered (%s). Stop it with "
                "`ultron stop` or run this one under a different XDG_STATE_HOME.",
                exc,
            )
            exit_code = 3
        else:
            logger.error("server failed to start: %s", exc)
            exit_code = 2
    except ServerError as exc:
        logger.error("%s", exc)
        exit_code = 2
    except PlatformError as exc:
        logger.error("%s", exc)
        exit_code = 2
    finally:
        if pid_path:
            clear_pid(pid_path)
    return exit_code


__all__ = [
    "banner",
    "clear_pid",
    "install_signal_handlers",
    "patched_runner",
    "prepare_environment",
    "serve",
    "uvicorn_kwargs",
    "write_pid",
]
