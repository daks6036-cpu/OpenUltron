"""Window management on X11 through EWMH: wmctrl when present, xprop otherwise."""

from __future__ import annotations

import re

from ultron_unix import shell
from ultron_unix.windows.base import Window, WindowBackend

# wmctrl -lpG row: id desktop pid x y w h host title...
_ROW = re.compile(
    r"^(0x[0-9a-fA-F]+)\s+(-?\d+)\s+(\d+)\s+(-?\d+)\s+(-?\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s*(.*)$"
)


def _normalise_id(value: str) -> str:
    """'0x01e00003' and '0x1e00003' are the same window."""
    try:
        return hex(int(value, 16))
    except (TypeError, ValueError):
        return value.lower()


def _active(dpy_id: str | None = None) -> str | None:
    if dpy_id is not None:
        return dpy_id
    result = shell.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], timeout=5)
    if not result.ok:
        return None
    match = re.search(r"(0x[0-9a-fA-F]+)", result.out)
    return _normalise_id(match.group(1)) if match else None


def _wm_class(win_id: str) -> str:
    result = shell.run(["xprop", "-id", win_id, "WM_CLASS"], timeout=5)
    if not result.ok:
        return ""
    values = re.findall(r'"([^"]*)"', result.out)
    return values[-1] if values else ""


def _parse_wmctrl(out: str, active: str | None) -> list[Window]:
    windows: list[Window] = []
    for line in out.splitlines():
        match = _ROW.match(line.strip())
        if not match:
            continue
        win_id, desktop, pid, x, y, width, height, _host, title = match.groups()
        windows.append(
            Window(
                id=_normalise_id(win_id),
                title=title.strip(),
                app=_wm_class(win_id),
                pid=int(pid) or None,
                rect=(int(x), int(y), int(width), int(height)),
                workspace=int(desktop) if int(desktop) >= 0 else None,
                focused=(active is not None and _normalise_id(win_id) == active),
                backend="x11",
            )
        )
    return windows


def _parse_xprop(out: str) -> list[Window]:
    """Fallback list from `xprop -root _NET_CLIENT_LIST` ids."""
    result = shell.run(["xprop", "-root", "_NET_CLIENT_LIST"], timeout=5)
    if not result.ok:
        return []
    ids = re.findall(r"0x[0-9a-fA-F]+", result.out)
    active = _active()
    windows: list[Window] = []
    for win_id in ids:
        info = shell.run(["xprop", "-id", win_id, "WM_NAME", "_NET_WM_NAME"], timeout=5)
        title = ""
        if info.ok:
            match = re.search(r'_NET_WM_NAME\(UTF8_STRING\) = "([^"]*)"', info.out) or re.search(
                r'WM_NAME\(STRING\) = "([^"]*)"', info.out
            )
            title = match.group(1) if match else ""
        windows.append(
            Window(
                id=_normalise_id(win_id),
                title=title,
                app=_wm_class(win_id),
                focused=(active is not None and _normalise_id(win_id) == active),
                backend="x11",
            )
        )
    return windows


class X11Windows(WindowBackend):
    name = "x11"

    def list(self) -> list[Window]:
        if shell.has("wmctrl"):
            result = shell.run(["wmctrl", "-lpG"], timeout=5)
            if result.ok:
                return _parse_wmctrl(result.out, _active())
            return []
        if shell.has("xprop"):
            return _parse_xprop("")
        return []

    def focus(self, window: Window) -> bool:
        if shell.has("wmctrl"):
            if shell.run(["wmctrl", "-ia", window.id], timeout=5).ok:
                return True
        if shell.has("xdotool"):
            return shell.run(["xdotool", "windowactivate", "--sync", window.id], timeout=8).ok
        return False

    def close(self, window: Window) -> bool:
        if shell.has("wmctrl"):
            return shell.run(["wmctrl", "-ic", window.id], timeout=5).ok
        if shell.has("xdotool"):
            return shell.run(["xdotool", "windowclose", window.id], timeout=5).ok
        return False


def active_window() -> Window | None:
    """The focused X11 window, or None when there is no active window."""
    active = _active()
    if not active:
        return None
    for window in X11Windows().list():
        if window.id == active:
            return window
    return None
