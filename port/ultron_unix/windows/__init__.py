"""Find, raise and close windows — the base every Pilot click is aimed at."""

from __future__ import annotations

from functools import lru_cache

from ultron_unix import detect
from ultron_unix.errors import UnsupportedFeature
from ultron_unix.windows.base import RecordingWindows, Window, WindowBackend

__all__ = [
    "RecordingWindows",
    "Window",
    "WindowBackend",
    "active",
    "backend",
    "close",
    "find",
    "focus",
    "focus_app",
    "list_windows",
    "reset",
    "switch_to_tab",
]

_BROWSERS = {
    "msedge",
    "chrome",
    "chromium",
    "firefox",
    "brave",
    "opera",
    "vivaldi",
    "safari",
    "zen",
    "librewolf",
}


@lru_cache(maxsize=1)
def backend() -> WindowBackend:
    if detect.is_macos():
        from ultron_unix.windows.macos_windows import MacWindows

        return MacWindows()
    desktop = (detect.desktop() or "").lower()
    if desktop in {"sway", "i3"}:
        from ultron_unix.windows.sway import SwayWindows

        return SwayWindows()
    if "kde" in desktop or "plasma" in desktop:
        from ultron_unix.windows.kde import KdeWindows

        return KdeWindows()
    if detect.session() == detect.X11:
        from ultron_unix.windows.x11 import X11Windows

        return X11Windows()
    if detect.session() == detect.WAYLAND and desktop in {"sway", "i3"}:
        from ultron_unix.windows.sway import SwayWindows

        return SwayWindows()
    raise UnsupportedFeature(
        "windows.enumerate",
        f"no window backend for session {detect.session()!r} / desktop {desktop or 'unknown'!r} "
        "(supported: X11, sway/i3, KDE with kdotool, macOS)",
    )


def reset() -> None:
    """Forget the cached window backend (tests change session and env)."""
    clear = getattr(backend, "cache_clear", None)
    if clear is not None:
        clear()


def list_windows() -> list[Window]:
    return backend().list()


def active() -> Window | None:
    for window in list_windows():
        if window.focused:
            return window
    return None


def find(app: str = "", title: str = "") -> Window | None:
    """The best window matching an app name, a title fragment, or both."""
    windows = list_windows()
    app_l = app.strip().lower()
    title_l = title.strip().lower()
    candidates = [
        window
        for window in windows
        if (not app_l or app_l in window.app.lower() or app_l in window.title.lower())
        and (not title_l or title_l in window.title.lower())
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda window: (not window.focused, -window.width * window.height))
    return candidates[0]


def focus(window: Window) -> bool:
    return backend().focus(window)


def focus_app(app: str) -> bool:
    window = find(app=app)
    return backend().focus(window) if window else False


def close(window: Window) -> bool:
    return backend().close(window)


def switch_to_tab(site: str) -> bool:
    """A window/browser already showing *site*: raise it instead of opening a tab."""
    needle = site.split(".")[0].strip().lower()
    if len(needle) < 3:
        return False
    for window in list_windows():
        if not window.title:
            continue
        title = window.title.lower()
        if needle in title and (
            any(browser in window.app.lower() for browser in _BROWSERS)
            or needle in window.app.lower()
        ):
            return focus(window)
    return False


def app_window(app: str) -> str | None:
    """Id of a running app's window (upstream's ``app_window`` returned an HWND)."""
    window = find(app=app)
    return window.id if window else None
