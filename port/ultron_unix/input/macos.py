"""Pointer and keyboard on macOS via CoreGraphics events."""

from __future__ import annotations

from ultron_unix import quartz
from ultron_unix.input.base import InputBackend


class MacBackend(InputBackend):
    name = "quartz"

    def position(self) -> tuple[int, int]:
        return quartz.position()

    def move(self, x: int, y: int) -> None:
        quartz.move(x, y)

    def click(self, x=None, y=None, *, button="left", double=False) -> None:
        if x is None or y is None:
            x, y = quartz.position()
        quartz.click(int(x), int(y), button=button, double=double)

    def scroll(self, steps: int, *, x=None, y=None) -> None:
        # macOS counts pixels; ~40 px per wheel notch keeps parity with X11.
        quartz.scroll(int(steps) * 40, x=x, y=y)

    def scroll_horizontal(self, steps: int, *, x=None, y=None) -> None:
        quartz.scroll_horizontal(int(steps) * 40, x=x, y=y)

    def drag(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        quartz.drag(start, end)

    def press(self, combo: str) -> None:
        quartz.press_combo(combo)

    def key_down(self, key: str) -> bool | None:
        return quartz.held(key)

    def type_text(self, text: str) -> None:
        quartz.type_text(text)
