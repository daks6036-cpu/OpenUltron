"""What kind of machine and desktop session are we on?

Every other module asks this instead of touching ``sys.platform`` directly, so
the port has exactly one answer to "which backend do I pick?".
"""

from __future__ import annotations

import os
import platform
import sys
from functools import lru_cache
from typing import Any

LINUX = "linux"
MACOS = "darwin"

# Display-server / session kinds.
X11 = "x11"
WAYLAND = "wayland"
QUARTZ = "quartz"
HEADLESS = "headless"


def os_name() -> str:
    """'linux' or 'darwin' (the two targets of this port)."""
    return (
        "darwin"
        if sys.platform == "darwin"
        else "linux" if sys.platform.startswith("linux") else sys.platform
    )


def is_linux() -> bool:
    return os_name() == LINUX


def is_macos() -> bool:
    return os_name() == MACOS


def is_supported() -> bool:
    """True on the platforms this package implements."""
    return is_linux() or is_macos()


@lru_cache(maxsize=1)
def machine() -> str:
    """Normalised CPU architecture: 'arm64' or 'x86_64'."""
    raw = platform.machine().lower()
    return {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}.get(
        raw, raw
    )


def session() -> str:
    """The display server Ultron has to draw and click in."""
    if is_macos():
        return QUARTZ
    if os.environ.get("WAYLAND_DISPLAY"):
        return WAYLAND
    kind = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if kind in (X11, WAYLAND):
        return kind
    if os.environ.get("DISPLAY"):
        return X11
    return HEADLESS


def has_display() -> bool:
    """Whether there is a display to draw in (False on a headless box)."""
    return session() != HEADLESS


def desktop() -> str | None:
    """Best-effort desktop environment name: 'gnome', 'kde', 'sway', ..."""
    if is_macos():
        return "aqua"
    explicit = os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or ""
    for name in explicit.replace(":", ";").split(";"):
        cleaned = name.strip().lower()
        if cleaned:
            return cleaned
    # Wayland compositors often only set their own variables.
    for var, name in (
        ("SWAYSOCK", "sway"),
        ("HYPRLAND_INSTANCE_SIGNATURE", "hyprland"),
        ("KDE_FULL_SESSION", "kde"),
        ("GNOME_DESKTOP_SESSION_ID", "gnome"),
    ):
        if os.environ.get(var):
            return name
    return None


@lru_cache(maxsize=1)
def distro() -> dict[str, str]:
    """ID, VERSION_ID and NAME from /etc/os-release (empty on macOS)."""
    if not is_linux():
        return {}
    info: dict[str, str] = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as handle:  # noqa: PTH123
            for line in handle:
                key, _, value = line.partition("=")
                if key.strip() in {"ID", "ID_LIKE", "VERSION_ID", "NAME", "PRETTY_NAME"}:
                    info[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    return info


@lru_cache(maxsize=1)
def macos_version() -> str:
    """'14.5' on macOS, '' elsewhere."""
    if not is_macos():
        return ""
    return platform.mac_ver()[0]


def summary() -> dict[str, Any]:
    """Everything the doctor command and bug reports need, in one dict."""
    return {
        "os": os_name(),
        "machine": machine(),
        "session": session(),
        "desktop": desktop(),
        "distro": distro(),
        "macos_version": macos_version(),
        "python": platform.python_version(),
        "supported": is_supported(),
    }
