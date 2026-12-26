"""Ultron as a hardened server: settings, hardening, runner, preflight, CLI.

    ultron-unix server init      # config + API key, both safely permissioned
    ultron-unix server check     # what would stop it from working
    ultron-unix server run       # start it (uvicorn, TLS or behind a proxy)
"""

from __future__ import annotations

from ultron_unix.host.settings import (
    ConfigError,
    ServerSettings,
    config_path,
    load_settings,
    write_config,
)

__all__ = [
    "ConfigError",
    "ServerSettings",
    "config_path",
    "load_settings",
    "serve",
    "write_config",
]


def serve(settings: ServerSettings) -> int:
    """Start the server (imported lazily so importing this package stays cheap)."""
    from ultron_unix.host.runner import serve as _serve

    return _serve(settings)
