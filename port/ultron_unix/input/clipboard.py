"""Clipboard read/write, used for typing text the keyboard mapping can't reach.

XTest and CGEvent can type ASCII (and, on macOS, any Unicode). On X11 a Devanagari
or emoji string has no keycode, so Pilot's fallback is: put it on the clipboard,
send the paste chord, put the user's clipboard back.
"""

from __future__ import annotations

from ultron_unix import detect, shell
from ultron_unix.errors import CommandMissing, PlatformError

_COPY: dict[str, list[list[str]]] = {
    "linux": [
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    ],
    "darwin": [["pbcopy"]],
}
_PASTE: dict[str, list[list[str]]] = {
    "linux": [
        ["wl-paste", "--no-newline"],
        ["xclip", "-selection", "clipboard", "-o"],
        ["xsel", "--clipboard", "--output"],
    ],
    "darwin": [["pbpaste"]],
}


def _command(table: dict[str, list[list[str]]]) -> list[str]:
    for argv in table.get(detect.os_name(), []):
        if shell.has(argv[0]):
            return argv
    raise CommandMissing(
        table.get(detect.os_name(), [["clipboard"]])[0][0],
        "install wl-clipboard (Wayland) or xclip (X11)",
    )


def copy(text: str) -> None:
    argv = _command(_COPY)
    result = shell.run(argv, timeout=5, input=text)
    if not result.ok:
        raise PlatformError(f"clipboard write failed: {result.err.strip()}")


def paste() -> str:
    argv = _command(_PASTE)
    result = shell.run(argv, timeout=5)
    if not result.ok:
        raise PlatformError(f"clipboard read failed: {result.err.strip()}")
    return result.out


def paste_combo() -> str:
    return "cmd+v" if detect.is_macos() else "ctrl+v"
