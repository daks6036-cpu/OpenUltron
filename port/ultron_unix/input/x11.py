"""Pointer and keyboard on X11 (and XWayland) via XTest."""

from __future__ import annotations

from ultron_unix import shell, xlib
from ultron_unix.input.base import InputBackend
from ultron_unix.input.clipboard import copy, paste_combo


class X11Backend(InputBackend):
    name = "x11"

    def position(self) -> tuple[int, int]:
        return xlib.pointer_position()

    def move(self, x: int, y: int) -> None:
        xlib.move(x, y)

    def click(self, x=None, y=None, *, button="left", double=False) -> None:
        if x is not None and y is not None:
            xlib.move(x, y)
        which = {
            "left": xlib.BUTTON_LEFT,
            "middle": xlib.BUTTON_MIDDLE,
            "right": xlib.BUTTON_RIGHT,
        }.get(button, xlib.BUTTON_LEFT)
        xlib.click(which, count=2 if double else 1)

    def scroll(self, steps: int, *, x=None, y=None) -> None:
        if x is not None and y is not None:
            xlib.move(x, y)
        xlib.scroll(steps < 0, steps=abs(int(steps)) or 1)

    def scroll_horizontal(self, steps: int, *, x=None, y=None) -> None:
        if x is not None and y is not None:
            xlib.move(x, y)
        xlib.scroll_horizontal(steps > 0, steps=abs(int(steps)) or 1)

    def drag(self, start: tuple[int, int], end: tuple[int, int], *, steps: int = 12) -> None:
        xlib.move(*start)
        xlib.button(xlib.BUTTON_LEFT, press=True)
        for step in range(1, steps + 1):
            x = start[0] + (end[0] - start[0]) * step / steps
            y = start[1] + (end[1] - start[1]) * step / steps
            xlib.move(round(x), round(y))
        xlib.button(xlib.BUTTON_LEFT, press=False)

    def press(self, combo: str) -> None:
        xlib.press_combo(combo)

    def key_down(self, key: str) -> bool | None:
        return xlib.held(key)

    def type_text(self, text: str) -> None:
        """ASCII through the keyboard mapping; anything else via clipboard paste."""
        if text.isascii():
            try:
                xlib.type_ascii(text)
                return
            except Exception:  # pragma: no cover - XTest unavailable
                pass
        if shell.has("xdotool"):
            if shell.run(["xdotool", "type", "--clearmodifiers", "--", text], timeout=30).ok:
                return
        copy(text)
        xlib.press_combo(paste_combo())
