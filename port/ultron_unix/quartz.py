"""macOS CoreGraphics through ctypes: real pointer, keyboard and typing.

The Windows build posted input through ``user32.SendInput``. The macOS
equivalent is ``CGEventPost`` into the HID event tap, which also needs the
process to hold the Accessibility permission — so :func:`trusted` exists to
tell the user what to grant instead of failing silently.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import time
from functools import lru_cache
from typing import Any

from ultron_unix.errors import PlatformError

# CGEventType values.
LEFT_MOUSE_DOWN = 1
LEFT_MOUSE_UP = 2
RIGHT_MOUSE_DOWN = 3
RIGHT_MOUSE_UP = 4
MOUSE_MOVED = 5
LEFT_MOUSE_DRAGGED = 6
KEY_DOWN = 10
KEY_UP = 11
SCROLL_WHEEL = 22
OTHER_MOUSE_DOWN = 25
OTHER_MOUSE_UP = 26
OTHER_MOUSE_DRAGGED = 27

HID_EVENT_TAP = 0

# CGEventFlags
FLAG_SHIFT = 0x00020000
FLAG_CONTROL = 0x00040000
FLAG_OPTION = 0x00080000
FLAG_COMMAND = 0x00100000

_MODIFIER_FLAGS = {
    "ctrl": FLAG_CONTROL,
    "control": FLAG_CONTROL,
    "shift": FLAG_SHIFT,
    "alt": FLAG_OPTION,
    "option": FLAG_OPTION,
    "opt": FLAG_OPTION,
    "cmd": FLAG_COMMAND,
    "command": FLAG_COMMAND,
    "super": FLAG_COMMAND,
    "win": FLAG_COMMAND,
    "meta": FLAG_COMMAND,
}

# Virtual key codes (Carbon kVK_*). Letters, digits and punctuation are here so
# chords like cmd+shift+4 work; free text goes through the Unicode path.
KEYCODES: dict[str, int] = {
    "a": 0,
    "s": 1,
    "d": 2,
    "f": 3,
    "h": 4,
    "g": 5,
    "z": 6,
    "x": 7,
    "c": 8,
    "v": 9,
    "b": 11,
    "q": 12,
    "w": 13,
    "e": 14,
    "r": 15,
    "y": 16,
    "t": 17,
    "1": 18,
    "2": 19,
    "3": 20,
    "4": 21,
    "6": 22,
    "5": 23,
    "=": 24,
    "9": 25,
    "7": 26,
    "-": 27,
    "8": 28,
    "0": 29,
    "]": 30,
    "o": 31,
    "u": 32,
    "[": 33,
    "i": 34,
    "p": 35,
    "return": 36,
    "enter": 36,
    "l": 37,
    "j": 38,
    "'": 39,
    "k": 40,
    ";": 41,
    "\\": 42,
    ",": 43,
    "/": 44,
    "n": 45,
    "m": 46,
    ".": 47,
    "tab": 48,
    "space": 49,
    "`": 50,
    "backspace": 51,
    "delete": 51,
    "escape": 53,
    "esc": 53,
    "f1": 122,
    "f2": 120,
    "f3": 99,
    "f4": 118,
    "f5": 96,
    "f6": 97,
    "f7": 98,
    "f8": 100,
    "f9": 101,
    "f10": 109,
    "f11": 103,
    "f12": 111,
    "f13": 105,
    "f14": 107,
    "f15": 113,
    "home": 115,
    "pageup": 116,
    "forwarddelete": 117,
    "end": 119,
    "pagedown": 121,
    "left": 123,
    "right": 124,
    "down": 125,
    "up": 126,
    "help": 114,
    "volumeup": 72,
    "volumedown": 73,
    "volumemute": 74,
}


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


@lru_cache(maxsize=1)
def _cg() -> Any:
    name = ctypes.util.find_library("CoreGraphics") or (
        "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
    )
    try:
        lib = ctypes.cdll.LoadLibrary(name)
    except OSError as exc:  # pragma: no cover - only runs on macOS
        raise PlatformError(f"CoreGraphics unavailable: {exc}") from exc
    lib.CGEventCreate.argtypes = [ctypes.c_void_p]
    lib.CGEventCreate.restype = ctypes.c_void_p
    lib.CGEventGetLocation.argtypes = [ctypes.c_void_p]
    lib.CGEventGetLocation.restype = CGPoint
    lib.CGEventCreateMouseEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        CGPoint,
        ctypes.c_uint32,
    ]
    lib.CGEventCreateMouseEvent.restype = ctypes.c_void_p
    lib.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
    lib.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
    lib.CGEventKeyboardSetUnicodeString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    lib.CGEventCreateScrollWheelEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_int32,
    ]
    lib.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
    lib.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    lib.CGEventSetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
    lib.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    lib.CFRelease.argtypes = [ctypes.c_void_p]
    return lib


@lru_cache(maxsize=1)
def _app_services() -> Any:
    name = ctypes.util.find_library("ApplicationServices") or (
        "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
    )
    try:
        lib = ctypes.cdll.LoadLibrary(name)
    except OSError as exc:  # pragma: no cover - only runs on macOS
        raise PlatformError(f"ApplicationServices unavailable: {exc}") from exc
    lib.AXIsProcessTrusted.restype = ctypes.c_bool
    return lib


def trusted() -> bool:
    """True when this process may post events and read the accessibility tree."""
    try:
        return bool(_app_services().AXIsProcessTrusted())
    except PlatformError:
        return False


def _post(event: Any) -> None:
    if not event:
        raise PlatformError("CoreGraphics refused to create the event")
    _cg().CGEventPost(HID_EVENT_TAP, event)
    _cg().CFRelease(event)


def position() -> tuple[int, int]:
    """Current pointer position in screen points."""
    lib = _cg()
    event = lib.CGEventCreate(None)
    if not event:
        raise PlatformError("CGEventCreate failed")
    point = lib.CGEventGetLocation(event)
    lib.CFRelease(event)
    return round(point.x), round(point.y)


def move(x: int, y: int) -> None:
    point = CGPoint(float(x), float(y))
    _post(_cg().CGEventCreateMouseEvent(None, MOUSE_MOVED, point, 0))


def click(x: int, y: int, *, button: str = "left", double: bool = False) -> None:
    """Click at (x, y): move first, then press/release like a real mouse."""
    lib = _cg()
    point = CGPoint(float(x), float(y))
    other = 2 if button == "middle" else 0
    down = (
        LEFT_MOUSE_DOWN
        if button == "left"
        else RIGHT_MOUSE_DOWN if button == "right" else OTHER_MOUSE_DOWN
    )
    up = (
        LEFT_MOUSE_UP
        if button == "left"
        else RIGHT_MOUSE_UP if button == "right" else OTHER_MOUSE_UP
    )
    _post(lib.CGEventCreateMouseEvent(None, MOUSE_MOVED, point, 0))
    clicks = 2 if double else 1
    for index in range(clicks):
        for kind in (down, up):
            event = lib.CGEventCreateMouseEvent(None, kind, point, other)
            if event and clicks > 1:
                # kCGMouseEventClickState = 1: this is what makes it a double-click.
                lib.CGEventSetIntegerValueField(event, 1, index + 1)
            _post(event)
        time.sleep(0.02)


def drag(start: tuple[int, int], end: tuple[int, int], *, steps: int = 12) -> None:
    lib = _cg()
    _post(lib.CGEventCreateMouseEvent(None, MOUSE_MOVED, CGPoint(*map(float, start)), 0))
    _post(lib.CGEventCreateMouseEvent(None, LEFT_MOUSE_DOWN, CGPoint(*map(float, start)), 0))
    for step in range(1, steps + 1):
        x = start[0] + (end[0] - start[0]) * step / steps
        y = start[1] + (end[1] - start[1]) * step / steps
        _post(lib.CGEventCreateMouseEvent(None, LEFT_MOUSE_DRAGGED, CGPoint(float(x), float(y)), 0))
        time.sleep(0.01)
    _post(lib.CGEventCreateMouseEvent(None, LEFT_MOUSE_UP, CGPoint(*map(float, end)), 0))


def scroll(steps: int, *, x: int | None = None, y: int | None = None) -> None:
    """Scroll at the pointer: positive steps scroll down, negative up."""
    if x is not None and y is not None:
        move(x, y)
    _post(_cg().CGEventCreateScrollWheelEvent(None, 0, 1, int(steps)))  # 0 = pixel units


def scroll_horizontal(steps: int, *, x: int | None = None, y: int | None = None) -> None:
    """Sideways scroll: axis 2 of the same wheel event; positive goes right."""
    if x is not None and y is not None:
        move(x, y)
    _post(_cg().CGEventCreateScrollWheelEvent(None, 0, 2, 0, int(steps)))


def keycode(key: str) -> int:
    name = key.strip().lower()
    if name in KEYCODES:
        return KEYCODES[name]
    raise PlatformError(f"no macOS keycode for {key!r}")


def held(name: str) -> bool:
    """Is the key down right now? CGEventSourceKeyState reads the session state."""
    lib = _cg()
    lib.CGEventSourceKeyState.argtypes = [ctypes.c_int, ctypes.c_ushort]
    lib.CGEventSourceKeyState.restype = ctypes.c_bool
    return bool(lib.CGEventSourceKeyState(0, keycode(name)))


def key(key: str, *, flags: int = 0) -> None:
    """Press and release one key, optionally with modifier flags held."""
    lib = _cg()
    code = keycode(key)
    for is_down in (True, False):
        event = lib.CGEventCreateKeyboardEvent(None, code, is_down)
        if flags:
            lib.CGEventSetFlags(event, flags)
        _post(event)


def parse_combo(combo: str) -> tuple[int, str]:
    """'cmd+shift+4' -> (flags, '4')."""
    parts = [part.strip() for part in combo.replace("-", "+").split("+") if part.strip()]
    if not parts:
        raise PlatformError("empty key combo")
    flags = 0
    for part in parts[:-1]:
        try:
            flags |= _MODIFIER_FLAGS[part.lower()]
        except KeyError as exc:
            raise PlatformError(f"unknown modifier {part!r}") from exc
    return flags, parts[-1]


def press_combo(combo: str) -> None:
    flags, name = parse_combo(combo)
    if name.isalpha() and name.isupper():
        flags |= FLAG_SHIFT
    key(name, flags=flags)


def type_text(text: str, *, interval: float = 0.01) -> None:
    """Type arbitrary Unicode by attaching the string to a key event."""
    lib = _cg()
    for char in text:
        if char == "\n":
            key("return")
            continue
        if char == "\t":
            key("tab")
            continue
        encoded = char.encode("utf-16-le")
        buffer = (ctypes.c_uint16 * (len(encoded) // 2)).from_buffer_copy(encoded)
        for is_down in (True, False):
            event = lib.CGEventCreateKeyboardEvent(None, 0, is_down)
            lib.CGEventKeyboardSetUnicodeString(event, ctypes.c_ulong(len(encoded) // 2), buffer)
            _post(event)
        time.sleep(interval)
