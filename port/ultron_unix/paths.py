"""XDG (Linux) and Library (macOS) locations for Ultron's files.

The Windows build scatters state next to the checkout and in ``%APPDATA%``.
Here everything is derived from the freedesktop base-directory spec on Linux
and from ``~/Library`` on macOS, so a distro package, a pip install and a
source checkout all behave the same.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from ultron_unix import detect

APP = "ultron"


def _home() -> Path:
    return Path.home()


def _env_path(var: str, *default: str) -> Path:
    raw = os.environ.get(var)
    return Path(raw) if raw else _home().joinpath(*default)


@lru_cache(maxsize=1)
def config_home() -> Path:
    return _env_path("XDG_CONFIG_HOME", ".config")


@lru_cache(maxsize=1)
def data_home() -> Path:
    return _env_path("XDG_DATA_HOME", ".local", "share")


@lru_cache(maxsize=1)
def cache_home() -> Path:
    return _env_path("XDG_CACHE_HOME", ".cache")


@lru_cache(maxsize=1)
def state_home() -> Path:
    return _env_path("XDG_STATE_HOME", ".local", "state")


def config_dir() -> Path:
    """Where config.toml, cloud-keys.env and desktop.json live."""
    if detect.is_macos():
        return _home() / "Library" / "Application Support" / APP
    return config_home() / APP


def data_dir() -> Path:
    if detect.is_macos():
        return _home() / "Library" / "Application Support" / APP / "data"
    return data_home() / APP


def cache_dir() -> Path:
    if detect.is_macos():
        return _home() / "Library" / "Caches" / APP
    return cache_home() / APP


def state_dir() -> Path:
    if detect.is_macos():
        return _home() / "Library" / "Logs" / APP
    return state_home() / APP


def log_dir() -> Path:
    return state_dir() / "logs"


def autostart_dir() -> Path:
    """Per-user XDG autostart directory (Linux)."""
    return config_home() / "autostart"


def systemd_user_dir() -> Path:
    """``~/.config/systemd/user`` — where the user service unit is installed."""
    return config_home() / "systemd" / "user"


def launch_agents_dir() -> Path:
    """``~/Library/LaunchAgents`` — the macOS equivalent of a user systemd unit."""
    return _home() / "Library" / "LaunchAgents"


def applications_dirs() -> list[Path]:
    """Where GUI apps are installed, in search order."""
    if detect.is_macos():
        return [
            Path("/Applications"),
            Path("/System/Applications"),
            Path("/Applications/Utilities"),
            Path("/System/Applications/Utilities"),
            _home() / "Applications",
        ]
    dirs = [
        _home() / ".local" / "share" / "applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
        _home() / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
        # Snap exports .desktop files here.
        Path("/var/lib/snapd/desktop/applications"),
    ]
    data_dirs = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    for raw in data_dirs.split(":"):
        if raw.strip():
            dirs.append(Path(raw.strip()) / "applications")
    seen: dict[Path, None] = {}
    for path in dirs:
        seen.setdefault(path, None)
    return list(seen)


def system_autostart_dirs() -> list[Path]:
    """System-wide autostart directories (Linux)."""
    dirs = [Path("/etc/xdg/autostart")]
    config_dirs = os.environ.get("XDG_CONFIG_DIRS", "/etc/xdg")
    for raw in config_dirs.split(":"):
        if raw.strip():
            dirs.append(Path(raw.strip()) / "autostart")
    seen: dict[Path, None] = {}
    for path in dirs:
        seen.setdefault(path, None)
    return list(seen)


def launch_agents_system_dir() -> Path:
    return Path("/Library/LaunchAgents")


def ensure(path: Path) -> Path:
    """mkdir -p and return the path (0700)."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:  # e.g. a filesystem without POSIX modes
        pass
    return path


def clear_cache() -> None:
    """Forget cached base directories (tests change XDG_* per case)."""
    for fn in (config_home, data_home, cache_home, state_home):
        fn.cache_clear()
