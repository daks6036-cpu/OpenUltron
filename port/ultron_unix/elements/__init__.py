"""What is on screen: the accessibility tree when there is one, OCR otherwise.

Delivery order, like the rest of the port: AT-SPI2 on a Linux desktop (every
GTK/Qt/Firefox/Chromium control with its rectangle), the OCR fallback
everywhere else — macOS, Wayland compositors that hide their tree, apps that
never export one. Both answer with the same :class:`Element` list, so Pilot's
click/type logic does not care which one ran.
"""

from __future__ import annotations

import os
from functools import lru_cache

from ultron_unix import detect
from ultron_unix.elements.base import (
    CLICKABLE,
    TEXT_ROLES,
    Element,
    ElementsBackend,
    RecordingElements,
)
from ultron_unix.elements.ocr import OcrElements
from ultron_unix.errors import UnsupportedFeature
from ultron_unix.windows import Window

__all__ = [
    "CLICKABLE",
    "TEXT_ROLES",
    "Element",
    "ElementsBackend",
    "OcrElements",
    "RecordingElements",
    "available",
    "backend",
    "find",
    "focused",
    "list",
    "reset",
]


@lru_cache(maxsize=1)
def backend() -> ElementsBackend:
    """The best element source on this box.

    ``ULTRON_UNIX_ELEMENTS=atspi|ocr|recording`` forces one (tests use
    ``recording``); otherwise AT-SPI is preferred when the library is present
    and falls back to OCR.
    """
    override = os.environ.get("ULTRON_UNIX_ELEMENTS", "").strip().lower()
    if override == "recording":
        return RecordingElements()
    if override == "ocr":
        return OcrElements()
    if detect.has_display() and not detect.is_macos():
        from ultron_unix.elements.atspi import AtspiElements

        atspi = AtspiElements()
        if override == "atspi" or atspi.available():
            return atspi
    return OcrElements()


def reset() -> None:
    clear = getattr(backend, "cache_clear", None)
    if clear is not None:
        clear()


def available() -> bool:
    source = backend()
    return source.available()


def list(window: Window) -> list[Element]:
    """The window's controls, in reading order (empty when it can't be read)."""
    if not detect.has_display():
        raise UnsupportedFeature(
            "elements.list",
            "there is no display to read",
            "run on a desktop session, or use the browser tools headless",
        )
    try:
        return backend().list(window)
    except UnsupportedFeature:
        raise
    except Exception:  # noqa: BLE001 - a window closing mid-read is not an error
        return []


def focused() -> Element | None:
    try:
        return backend().focused()
    except Exception:  # noqa: BLE001
        return None


def find(window: Window, name: str) -> Element | None:
    """The control written closest to *name*: exact first, then the tightest match."""
    want = name.strip().lower()
    if not want:
        return None
    best: Element | None = None
    for element in list(window):
        label = element.name.strip().lower()
        if label == want:
            return element
        if want in label and (best is None or len(label) < len(best.name)):
            best = element
    return best
