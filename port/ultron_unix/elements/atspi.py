"""AT-SPI2: the accessibility tree every GTK/Qt/Firefox/Chromium app exports.

This is Linux's answer to UI Automation — the same information (control name,
role, screen rectangle), read through ``pyatspi`` so Pilot can click a button by
name instead of guessing at pixels. The module imports pyatspi lazily so the
port still installs and runs (on the OCR fallback) without it.
"""

from __future__ import annotations

from typing import Any

from ultron_unix.elements.base import Element
from ultron_unix.errors import UnsupportedFeature
from ultron_unix.windows import Window

# AT-SPI role name -> the role names the rest of the port uses.
_ROLES = {
    "push button": "Button",
    "toggle button": "ToggleButton",
    "link": "Link",
    "menu item": "MenuItem",
    "check menu item": "MenuItem",
    "radio menu item": "MenuItem",
    "menu": "Menu",
    "page tab": "Tab",
    "page tab list": "Tab",
    "list item": "ListItem",
    "check box": "CheckBox",
    "check menu item ": "CheckBox",
    "radio button": "RadioButton",
    "tree item": "TreeItem",
    "entry": "Entry",
    "text": "Text",
    "password text": "TextField",
    "combo box": "ComboBox",
    "spin button": "SpinButton",
    "slider": "Slider",
    "document frame": "Document",
    "document web": "Document",
    "heading": "Heading",
    "label": "Label",
    "table cell": "ListItem",
    "icon": "Button",
}
# Containers describe the window, not something to aim at.
_SKIP = {
    "application",
    "dialog",
    "filler",
    "frame",
    "panel",
    "separator",
    "scroll pane",
    "unknown",
    "viewport",
    "window",
}
_MAX_NODES = 4000


def _pyatspi() -> Any:
    try:
        import pyatspi  # noqa: PLC0415 - optional, only needed on a real desktop
    except ImportError as exc:  # pragma: no cover - depends on the box
        raise UnsupportedFeature(
            "elements.atspi",
            "pyatspi is not installed",
            "install python3-pyatspi (apt) or the 'pyatspi' wheel, else the OCR "
            "fallback is used",
        ) from exc
    return pyatspi


class AtspiElements:
    """Read a window's controls through AT-SPI2."""

    name = "atspi"

    def available(self) -> bool:
        try:
            _pyatspi()
        except UnsupportedFeature:
            return False
        return True

    # -- tree walking -------------------------------------------------------

    def _applications(self) -> list[Any]:
        desktop = _pyatspi().Registry.getDesktop(0)
        return [desktop.getChildAtIndex(i) for i in range(desktop.childCount)]

    def _application(self, window: Window) -> Any | None:
        """The AT-SPI application behind *window*: by app name, then by title."""
        want_app = (window.app or "").strip().lower()
        want_title = (window.title or "").strip().lower()
        apps = self._applications()
        for app in apps:
            name = (getattr(app, "name", "") or "").lower()
            if want_app and (want_app in name or name in want_app):
                return app
        for app in apps:
            for frame in _frames(app):
                if want_title and want_title in (getattr(frame, "name", "") or "").lower():
                    return app
        return None

    def list(self, window: Window) -> list[Element]:
        pyatspi = _pyatspi()
        app = self._application(window)
        if app is None:
            return []
        want_title = (window.title or "").strip().lower()
        frames = _frames(app)
        # The window's own frame first, so a second window of the same app
        # doesn't answer with the other one's controls.
        frames.sort(
            key=lambda frame: want_title not in (getattr(frame, "name", "") or "").lower()
        )
        out: list[Element] = []
        seen = 0
        for frame in frames:
            for acc in _walk(frame, pyatspi):
                seen += 1
                if seen > _MAX_NODES:
                    break
                element = _element(acc, pyatspi)
                if element is not None and element.name:
                    out.append(element)
            if out:
                break
        return out

    def focused(self) -> Element | None:
        """Not exposed by pyatspi without a registry listener; None means unknown."""
        return None


def _frames(app: Any) -> list[Any]:
    out = []
    for i in range(getattr(app, "childCount", 0)):
        child = app.getChildAtIndex(i)
        role = (getattr(child, "getRoleName", lambda: "")() or "").lower()
        if role in {"frame", "window", "dialog", "alert", "file chooser"}:
            out.append(child)
    return out


def _walk(root: Any, pyatspi: Any):  # noqa: ANN201 - pyatspi proxies
    """Depth-first over the tree, parents before children (reading order)."""
    stack = [root]
    while stack:
        acc = stack.pop()
        yield acc
        try:
            kids = [acc.getChildAtIndex(i) for i in range(acc.childCount)]
        except Exception:  # noqa: BLE001 - a window closing mid-walk
            continue
        stack.extend(reversed(kids))


def _element(acc: Any, pyatspi: Any) -> Element | None:
    try:
        role_name = (acc.getRoleName() or "").lower()
    except Exception:  # noqa: BLE001
        return None
    if role_name in _SKIP:
        return None
    try:
        extents = acc.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    except Exception:  # noqa: BLE001 - no component interface on this node
        return None
    if extents is None or extents.width <= 0 or extents.height <= 0:
        return None
    name = (getattr(acc, "name", "") or "").strip()
    state = getattr(acc, "state", None)
    try:
        focused = bool(state and state.contains(pyatspi.STATE_FOCUSED))
    except Exception:  # noqa: BLE001
        focused = False
    return Element(
        name=name[:120],
        role=_ROLES.get(role_name, role_name.title().replace(" ", "")),
        x=extents.x + extents.width // 2,
        y=extents.y + extents.height // 2,
        password=role_name == "password text"
        or (role_name == "entry" and getattr(acc, "getRoleName", lambda: "")() == "password text"),
        w=extents.width,
        h=extents.height,
        focused=focused,
    )
