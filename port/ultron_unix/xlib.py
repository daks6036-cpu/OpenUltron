"""X11 through ctypes: pointer, keyboard and idle time with no helper binaries.

Ultron's Windows build called ``user32`` directly. The X11 equivalent is
XTest (pointer/keyboard) and the XScreenSaver extension (idle time), both of
which are plain C libraries, so this module binds them with ctypes and needs
nothing installed. Only used when the session is X11 (or XWayland).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import time
from functools import lru_cache
from typing import Any

from ultron_unix.errors import PlatformError

# X11 key symbols that have no printable ASCII equivalent.
_SPECIAL_KEYSYMS = {
    "return": "Return",
    "enter": "Return",
    "tab": "Tab",
    "escape": "Escape",
    "esc": "Escape",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "printscreen": "Print",
    "menu": "Menu",
    "capslock": "Caps_Lock",
}

# Printable ASCII -> (keysym name, needs shift). The keysym name is what
# XStringToKeysym understands, and its keycode is shared with the unshifted
# partner on the same physical key.
_PUNCTUATION: dict[str, tuple[str, bool]] = {
    " ": ("space", False),
    "!": ("exclam", True),
    '"': ("quotedbl", True),
    "#": ("numbersign", True),
    "$": ("dollar", True),
    "%": ("percent", True),
    "&": ("ampersand", True),
    "'": ("apostrophe", False),
    "(": ("parenleft", True),
    ")": ("parenright", True),
    "*": ("asterisk", True),
    "+": ("plus", True),
    ",": ("comma", False),
    "-": ("minus", False),
    ".": ("period", False),
    "/": ("slash", False),
    ":": ("colon", True),
    ";": ("semicolon", False),
    "<": ("less", True),
    "=": ("equal", False),
    ">": ("greater", True),
    "?": ("question", True),
    "@": ("at", True),
    "[": ("bracketleft", False),
    "\\": ("backslash", False),
    "]": ("bracketright", False),
    "^": ("asciicircum", True),
    "_": ("underscore", True),
    "`": ("grave", False),
    "{": ("braceleft", True),
    "|": ("bar", True),
    "}": ("braceright", True),
    "~": ("asciitilde", True),
    "\n": ("Return", False),
    "\t": ("Tab", False),
}

_MODIFIER_KEYSYMS = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "shift": "Shift_L",
    "alt": "Alt_L",
    "option": "Alt_L",
    "opt": "Alt_L",
    "super": "Super_L",
    "win": "Super_L",
    "meta": "Super_L",
    "cmd": "Super_L",
    "command": "Super_L",
}

# XTest event types for buttons.
BUTTON_LEFT = 1
BUTTON_MIDDLE = 2
BUTTON_RIGHT = 3
BUTTON_WHEEL_UP = 4
BUTTON_WHEEL_DOWN = 5
BUTTON_WHEEL_LEFT = 6
BUTTON_WHEEL_RIGHT = 7


class _XScreenSaverInfo(ctypes.Structure):
    _fields_ = [
        ("window", ctypes.c_ulong),
        ("state", ctypes.c_int),
        ("kind", ctypes.c_int),
        ("til_or_since", ctypes.c_ulong),
        ("idle", ctypes.c_ulong),
        ("eventMask", ctypes.c_ulong),
    ]


@lru_cache(maxsize=1)
def _x11() -> Any:
    name = ctypes.util.find_library("X11") or "libX11.so.6"
    try:
        lib = ctypes.cdll.LoadLibrary(name)
    except OSError as exc:  # pragma: no cover - headless CI
        raise PlatformError(f"libX11 not available: {exc}") from exc
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XStringToKeysym.argtypes = [ctypes.c_char_p]
    lib.XStringToKeysym.restype = ctypes.c_ulong
    lib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XKeysymToKeycode.restype = ctypes.c_ubyte
    lib.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.XFlush.argtypes = [ctypes.c_void_p]
    lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XQueryPointer.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint),
    ]
    return lib


@lru_cache(maxsize=1)
def _xtst() -> Any:
    name = ctypes.util.find_library("Xtst") or "libXtst.so.6"
    try:
        lib = ctypes.cdll.LoadLibrary(name)
    except OSError as exc:  # pragma: no cover - headless CI
        raise PlatformError(f"libXtst not available: {exc}") from exc
    lib.XTestFakeMotionEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    lib.XTestFakeButtonEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    lib.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
    return lib


@lru_cache(maxsize=1)
def _xss() -> Any:
    name = ctypes.util.find_library("Xss") or "libXss.so.1"
    try:
        lib = ctypes.cdll.LoadLibrary(name)
    except OSError as exc:  # pragma: no cover - headless CI
        raise PlatformError(f"libXss not available: {exc}") from exc
    lib.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XScreenSaverInfo)
    lib.XScreenSaverQueryInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(_XScreenSaverInfo),
    ]
    return lib


@lru_cache(maxsize=1)
def display() -> ctypes.c_void_p:
    """The cached X display handle."""
    handle = _x11().XOpenDisplay(None)
    if not handle:
        raise PlatformError("cannot open X display (is DISPLAY set?)")
    return handle


def root_window() -> int:
    return int(_x11().XDefaultRootWindow(display()))


def flush() -> None:
    _x11().XFlush(display())


def sync() -> None:
    _x11().XSync(display(), 0)


def pointer_position() -> tuple[int, int]:
    """Current pointer position in root-window coordinates."""
    lib, dpy, root = _x11(), display(), root_window()
    root_ret = ctypes.c_ulong()
    child = ctypes.c_ulong()
    root_x, root_y = ctypes.c_int(), ctypes.c_int()
    win_x, win_y = ctypes.c_int(), ctypes.c_int()
    mask = ctypes.c_uint()
    ok = lib.XQueryPointer(
        dpy,
        root,
        ctypes.byref(root_ret),
        ctypes.byref(child),
        ctypes.byref(root_x),
        ctypes.byref(root_y),
        ctypes.byref(win_x),
        ctypes.byref(win_y),
        ctypes.byref(mask),
    )
    if not ok:
        raise PlatformError("XQueryPointer failed")
    return root_x.value, root_y.value


def move(x: int, y: int) -> None:
    """Warp the pointer (XTest, so the app sees a real motion event)."""
    _xtst().XTestFakeMotionEvent(display(), -1, int(x), int(y), 0)
    flush()


def button(which: int, *, press: bool) -> None:
    _xtst().XTestFakeButtonEvent(display(), int(which), 1 if press else 0, 0)
    flush()


def click(which: int = BUTTON_LEFT, *, count: int = 1, delay: float = 0.03) -> None:
    for _ in range(max(1, count)):
        button(which, press=True)
        button(which, press=False)
        time.sleep(delay)


def scroll(up: bool, steps: int = 3) -> None:
    """Wheel events: X11 maps the wheel to buttons 4 (up) and 5 (down)."""
    which = BUTTON_WHEEL_UP if up else BUTTON_WHEEL_DOWN
    for _ in range(max(1, steps)):
        click(which, delay=0.01)


def scroll_horizontal(right: bool, steps: int = 3) -> None:
    """Sideways wheel: X11 maps it to buttons 6 (left) and 7 (right)."""
    which = BUTTON_WHEEL_RIGHT if right else BUTTON_WHEEL_LEFT
    for _ in range(max(1, steps)):
        click(which, delay=0.01)


def keysym_name(key: str) -> tuple[str, bool]:
    """Map a key token ('a', 'A', '!', 'Return', 'f4') to (keysym name, shift)."""
    if key in _PUNCTUATION:  # '\n' and '\t' must not be stripped away
        return _PUNCTUATION[key]
    cleaned = key.strip()
    lowered = cleaned.lower()
    if lowered in _SPECIAL_KEYSYMS:
        return _SPECIAL_KEYSYMS[lowered], False
    if len(cleaned) == 1:
        if cleaned in _PUNCTUATION:
            return _PUNCTUATION[cleaned]
        if cleaned.isalpha() and cleaned.isascii():
            return (cleaned.lower(), cleaned.isupper())
        if cleaned.isdigit():
            return cleaned, False
    if len(cleaned) > 1 and cleaned[0] in "fF" and cleaned[1:].isdigit():
        return f"F{int(cleaned[1:])}", False
    return cleaned, False


def keycode(keysym: str) -> int:
    sym = _x11().XStringToKeysym(keysym.encode())
    if not sym:
        raise PlatformError(f"unknown key {keysym!r}")
    code = _x11().XKeysymToKeycode(display(), sym)
    if not code:
        raise PlatformError(f"no keycode for {keysym!r}")
    return int(code)


def held(key: str) -> bool:
    """Is *key* (by name, e.g. 'Escape') down right now? XQueryKeymap reads it."""
    name, _shift = keysym_name(key)
    code = keycode(name)
    mask = (ctypes.c_char * 32)()
    _x11().XQueryKeymap(display(), mask)
    raw = bytes(mask)
    return bool(raw[code // 8] & (1 << (code % 8)))


def key_event(code: int, *, press: bool) -> None:
    _xtst().XTestFakeKeyEvent(display(), int(code), 1 if press else 0, 0)


def tap(code: int) -> None:
    key_event(code, press=True)
    key_event(code, press=False)
    flush()


def modifier_codes(mods: list[str]) -> list[int]:
    return [
        keycode(_MODIFIER_KEYSYMS[mod.lower()]) for mod in mods if mod.lower() in _MODIFIER_KEYSYMS
    ]


def parse_combo(combo: str) -> tuple[list[str], str]:
    """'ctrl+shift+T' -> (['ctrl', 'shift'], 't') with the shift folded into the key."""
    parts = [part.strip() for part in combo.replace("-", "+").split("+") if part.strip()]
    if not parts:
        raise PlatformError("empty key combo")
    key = parts[-1]
    mods = [part.lower() for part in parts[:-1]]
    if key.isalpha() and key.isupper():
        if "shift" not in mods:
            mods.append("shift")
        key = key.lower()
    return mods, key


def press_combo(combo: str) -> None:
    """Press and release a chord such as 'ctrl+shift+t' or 'alt+F4'."""
    mods, key = parse_combo(combo)
    name, shift = keysym_name(key)
    if shift and "shift" not in mods:
        mods.append("shift")
    held = modifier_codes(mods)
    target = keycode(name)
    for code in held:
        key_event(code, press=True)
    tap(target)
    for code in reversed(held):
        key_event(code, press=False)
    flush()


def type_ascii(text: str, *, interval: float = 0.0) -> None:
    """Type characters through the keyboard mapping (ASCII only)."""
    for char in text:
        name, shift = keysym_name(char)
        held = [keycode("Shift_L")] if shift else []
        for code in held:
            key_event(code, press=True)
        tap(keycode(name))
        for code in held:
            key_event(code, press=False)
        flush()
        if interval:
            time.sleep(interval)


def idle_seconds() -> float | None:
    """XScreenSaver idle time in seconds, or None when the extension is absent."""
    try:
        lib, dpy = _xss(), display()
    except PlatformError:
        return None
    info = lib.XScreenSaverAllocInfo()
    if not info:
        return None
    if not lib.XScreenSaverQueryInfo(dpy, root_window(), info):
        return None
    return info.contents.idle / 1000.0
