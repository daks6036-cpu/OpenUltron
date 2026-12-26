"""Pointer and keyboard on Wayland through ydotool/dotool/wtype.

Wayland deliberately gives no protocol for warping the pointer to a coordinate,
so `click(x, y)` is only possible where the compositor exposes one through
kdotool (KDE) or dotool. Everything else degrades to relative moves plus
AT-SPI element actions, which is why the capability matrix marks
``input.absolute_pointer`` unavailable here.
"""

from __future__ import annotations

from ultron_unix import detect, shell
from ultron_unix.errors import CommandMissing, UnsupportedFeature
from ultron_unix.input.base import InputBackend
from ultron_unix.input.clipboard import copy, paste_combo

_BUTTON_CODES = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}


def _ydotool() -> str | None:
    for name in ("ydotool", "dotool"):
        if shell.has(name):
            return name
    return None


class WaylandBackend(InputBackend):
    name = "wayland"

    def _tool(self) -> str:
        tool = _ydotool()
        if tool is None:
            raise CommandMissing("ydotool", "install ydotool and start ydotoold")
        return tool

    def supports_absolute_pointer(self) -> bool:
        return (
            detect.desktop() is not None
            and "kde" in (detect.desktop() or "")
            and shell.has("kdotool")
        )

    def position(self) -> tuple[int, int]:
        raise UnsupportedFeature("input.pointer", "Wayland hides the pointer position from clients")

    def move(self, x: int, y: int) -> None:
        tool = self._tool()
        if tool == "kdotool" or self.supports_absolute_pointer():
            shell.run(["kdotool", "mousemove", str(x), str(y)], timeout=5)
            return
        raise UnsupportedFeature(
            "input.absolute_pointer",
            "Wayland cannot warp the pointer: use element-based clicking (AT-SPI) instead",
        )

    def click(self, x=None, y=None, *, button="left", double=False) -> None:
        if x is not None and y is not None:
            self.move(x, y)
        tool = self._tool()
        code = _BUTTON_CODES.get(button, _BUTTON_CODES["left"])
        if tool == "ydotool":
            presses = 2 if double else 1
            shell.run(["ydotool", "click", *([code] * presses)], timeout=5)
        else:
            shell.run([tool, "click", button], timeout=5)
            if double:
                shell.run([tool, "click", button], timeout=5)

    def scroll(self, steps: int, *, x=None, y=None) -> None:
        tool = self._tool()
        if x is not None and y is not None:
            try:
                self.move(x, y)
            except UnsupportedFeature:
                pass
        amount = int(steps) * 120
        if tool == "ydotool":
            shell.run(["ydotool", "mousemove", "--wheel", "--", str(amount)], timeout=5)
        else:
            shell.run([tool, "wheel", str(amount)], timeout=5)

    def scroll_horizontal(self, steps: int, *, x=None, y=None) -> None:
        raise UnsupportedFeature(
            "input.scroll_horizontal",
            "ydotool and wtype only send a vertical wheel",
            "hold shift and turn the wheel, or scroll with the arrow keys",
        )

    def drag(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        self.move(*start)
        tool = self._tool()
        if tool == "ydotool":
            shell.run(["ydotool", "mousedown", "0xC0"], timeout=5)
            shell.run(
                ["ydotool", "mousemove", "--", str(end[0] - start[0]), str(end[1] - start[1])],
                timeout=5,
            )
            shell.run(["ydotool", "mouseup", "0xC0"], timeout=5)
        else:
            raise UnsupportedFeature("input.pointer", "drag needs ydotool on Wayland")

    def press(self, combo: str) -> None:
        if not shell.has("ydotool"):
            raise CommandMissing("ydotool", "install ydotool for keyboard chords on Wayland")
        shell.run(["ydotool", "key", _ydotool_combo(combo)], timeout=5)

    def type_text(self, text: str) -> None:
        if shell.has("wtype"):
            if shell.run(["wtype", "--", text], timeout=60).ok:
                return
        if shell.has("ydotool"):
            if shell.run(["ydotool", "type", "--file", "-"], timeout=60, input=text).ok:
                return
        copy(text)
        self.press(paste_combo())


_MODIFIER_NAMES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "shift": "shift",
    "alt": "alt",
    "option": "alt",
    "super": "super",
    "win": "super",
    "meta": "super",
    "cmd": "super",
}


def _ydotool_combo(combo: str) -> str:
    """'ctrl+shift+T' -> 'ctrl+shift+t' (the form `ydotool key` accepts)."""
    parts = [part.strip() for part in combo.replace("-", "+").split("+") if part.strip()]
    mods = [_MODIFIER_NAMES.get(part.lower(), part.lower()) for part in parts[:-1]]
    key = parts[-1]
    if key.isalpha() and key.isupper():
        mods.append("shift")
        key = key.lower()
    return "+".join([*mods, key])
