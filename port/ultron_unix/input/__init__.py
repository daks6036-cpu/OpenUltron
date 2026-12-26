"""Pick the right pointer/keyboard backend for this session and expose it flat."""

from __future__ import annotations

import os
from functools import lru_cache

from ultron_unix import capabilities, detect  # noqa: F401 - capabilities for reset()
from ultron_unix.errors import UnsupportedFeature
from ultron_unix.input.base import InputBackend, RecordingBackend

__all__ = [
    "InputBackend",
    "RecordingBackend",
    "backend",
    "click",
    "drag",
    "key_down",
    "move",
    "position",
    "press",
    "reset",
    "scroll",
    "scroll_horizontal",
    "type_text",
]


@lru_cache(maxsize=1)
def backend() -> InputBackend:
    """The backend for this session.

    ``ULTRON_UNIX_INPUT=recording`` forces the in-memory backend, which is how
    the test-suite drives Pilot's click logic without a desktop.
    """
    override = os.environ.get("ULTRON_UNIX_INPUT", "").strip().lower()
    if override == "recording":
        return RecordingBackend()
    if detect.is_macos():
        from ultron_unix.input.macos import MacBackend

        return MacBackend()
    if detect.session() == detect.X11:
        from ultron_unix.input.x11 import X11Backend

        return X11Backend()
    if detect.session() == detect.WAYLAND:
        from ultron_unix.input.wayland import WaylandBackend

        return WaylandBackend()
    raise UnsupportedFeature("input.pointer", "no display server: nothing to point at")


def reset() -> None:
    """Forget the cached backend (tests change session and env)."""
    clear = getattr(backend, "cache_clear", None)
    if clear is not None:
        clear()


def position() -> tuple[int, int]:
    return backend().position()


def move(x: int, y: int) -> None:
    backend().move(x, y)


def click(
    x: int | None = None, y: int | None = None, *, button: str = "left", double: bool = False
) -> None:
    backend().click(x, y, button=button, double=double)


def scroll(steps: int, *, x: int | None = None, y: int | None = None) -> None:
    backend().scroll(steps, x=x, y=y)


def key_down(key: str) -> bool | None:
    """Is *key* held right now? None where the platform cannot tell."""
    return backend().key_down(key)


def scroll_horizontal(steps: int, *, x: int | None = None, y: int | None = None) -> None:
    backend().scroll_horizontal(steps, x=x, y=y)


def drag(start: tuple[int, int], end: tuple[int, int]) -> None:
    backend().drag(start, end)


def press(combo: str) -> None:
    backend().press(combo)


def type_text(text: str) -> None:
    backend().type_text(text)
