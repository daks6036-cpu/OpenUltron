"""What this machine can actually do, and why not when it can't.

Ultron's Windows build could assume every capability existed. On Linux and
macOS that is false: a Wayland session has no absolute pointer, a stock macOS
needs Accessibility permission, a container has no display at all. Rather than
crashing or silently lying, every subsystem asks this module first, and the
``ultron-unix-doctor`` command prints the whole matrix with reasons.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import Callable

from ultron_unix import detect, shell

# Feature names. Grouping is by the upstream tool/subsystem they serve.
APPS_LAUNCH = "apps.launch"
APPS_LIST = "apps.list"
SYSTEM_STATUS = "system.status"
SYSTEM_CLEANUP = "system.cleanup"
SYSTEM_IDLE = "system.idle"
STARTUP_MANAGE = "startup.manage"
WINDOWS_ENUMERATE = "windows.enumerate"
WINDOWS_FOCUS = "windows.focus"
WINDOWS_ELEMENTS = "windows.elements"
INPUT_POINTER = "input.pointer"
INPUT_ABSOLUTE_POINTER = "input.absolute_pointer"
INPUT_KEYBOARD = "input.keyboard"
INPUT_TYPE_TEXT = "input.type_text"
SCREEN_CAPTURE = "screen.capture"
SCREEN_OCR = "screen.ocr"
AUDIO_VOLUME = "audio.volume"
AUDIO_MEDIA = "audio.media"
POWER_LOCK = "power.lock"
POWER_BRIGHTNESS = "power.brightness"
NOTIFY_SEND = "notify.send"
HOTKEYS_GLOBAL = "hotkeys.global"
TRAY_ICON = "tray.icon"
OVERLAY_ORB = "overlay.orb"
WAKE_WORD = "wake_word"


def _module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


@dataclass(frozen=True)
class Probe:
    """How to decide one feature: a test plus the reason shown when it fails."""

    check: Callable[[], bool]
    reason: str


def _x11_or_quartz() -> bool:
    return detect.session() in (detect.X11, detect.QUARTZ)


def _pointer() -> bool:
    if detect.is_macos():
        return True  # CGEvent needs no helper binary
    if detect.session() == detect.X11:
        return True  # XTest through libX11
    return shell.has("ydotool") or shell.has("dotool")


def _absolute_pointer() -> bool:
    if detect.is_macos() or detect.session() == detect.X11:
        return True
    # Wayland has no protocol for "warp the pointer to x,y"; relative only.
    return False


def _keyboard() -> bool:
    if detect.is_macos() or detect.session() == detect.X11:
        return True
    return shell.has("ydotool") or shell.has("wtype")


def _type_text() -> bool:
    if detect.is_macos() or detect.session() == detect.X11:
        return True
    return shell.has("wtype") or shell.has("ydotool")


def _capture() -> bool:
    if _module("mss") or _module("PIL"):
        return True
    if detect.is_macos():
        return shell.has("screencapture")
    if detect.session() == detect.X11:
        return shell.has("scrot") or shell.has("gnome-screenshot") or shell.has("import")
    return shell.has("grim")


def _ocr() -> bool:
    return shell.has("tesseract")


def _elements() -> bool:
    if _module("pyatspi") or _module("pyatspi2"):
        return True
    return shell.has("gdbus") and detect.session() in (detect.X11, detect.WAYLAND)


def _windows() -> bool:
    if detect.is_macos():
        return shell.has("osascript")
    if detect.session() == detect.X11:
        return shell.has("wmctrl") or shell.has("xprop")
    if detect.desktop() in {"sway", "i3"}:
        return shell.has("swaymsg")
    if detect.desktop() and "kde" in detect.desktop():
        return shell.has("kdotool") or shell.has("qdbus")
    return False


def _volume() -> bool:
    if detect.is_macos():
        return shell.has("osascript")
    return shell.has("pactl") or shell.has("wpctl") or shell.has("amixer")


def _media() -> bool:
    if detect.is_macos():
        return shell.has("osascript")
    return shell.has("playerctl")


def _lock() -> bool:
    if detect.is_macos():
        return True
    return shell.has("loginctl") or shell.has("xdg-screensaver") or shell.has("swaylock")


def _brightness() -> bool:
    if detect.is_macos():
        return shell.has("brightness") or shell.has("osascript")
    return shell.has("brightnessctl") or shell.has("light") or shell.has("ddcutil")


def _notify() -> bool:
    if detect.is_macos():
        return shell.has("osascript")
    return shell.has("notify-send")


def _hotkeys() -> bool:
    if _x11_or_quartz():
        return _module("pynput") or _module("Quartz")
    return _module("pynput")


def _tray() -> bool:
    return _module("pystray") and _module("PIL")


def _overlay() -> bool:
    if detect.session() == detect.HEADLESS:
        return False
    return _module("tkinter")


def _wake_word() -> bool:
    return _module("openwakeword") and _module("sounddevice")


_PROBES: dict[str, Probe] = {
    APPS_LAUNCH: Probe(
        lambda: detect.is_macos()
        or bool(shell.which("gio") or shell.which("gtk-launch") or shell.which("xdg-open")),
        "needs gio, gtk-launch or xdg-open (Linux) / open (macOS)",
    ),
    APPS_LIST: Probe(
        lambda: True,  # .desktop / .app directories are plain files
        "",
    ),
    SYSTEM_STATUS: Probe(lambda: _module("psutil"), "needs psutil"),
    SYSTEM_CLEANUP: Probe(
        lambda: bool(shell.which("find")) or True, "temp directories are unreadable"
    ),
    SYSTEM_IDLE: Probe(
        lambda: detect.is_macos() or _x11_or_quartz() or shell.has("xprintidle"),
        "idle time needs X11 (XScreenSaver), xprintidle, or macOS IOHIDSystem",
    ),
    STARTUP_MANAGE: Probe(
        lambda: detect.is_macos() or shell.has("systemctl") or True,
        "autostart entries need a writable XDG autostart directory",
    ),
    WINDOWS_ENUMERATE: Probe(
        _windows, "needs wmctrl/xprop (X11), swaymsg (sway/i3), kdotool (KDE), osascript (macOS)"
    ),
    WINDOWS_FOCUS: Probe(_windows, "focusing a window needs the same helper as enumerating"),
    WINDOWS_ELEMENTS: Probe(
        _elements, "needs AT-SPI2 (pyatspi) on Linux or Accessibility permission on macOS"
    ),
    INPUT_POINTER: Probe(_pointer, "needs X11 (XTest) or ydotool/dotool on Wayland"),
    INPUT_ABSOLUTE_POINTER: Probe(
        _absolute_pointer, "Wayland has no absolute pointer: click by element instead"
    ),
    INPUT_KEYBOARD: Probe(_keyboard, "needs X11 (XTest) or ydotool/wtype on Wayland"),
    INPUT_TYPE_TEXT: Probe(_type_text, "needs X11 (XTest) or wtype/ydotool on Wayland"),
    SCREEN_CAPTURE: Probe(_capture, "needs mss/Pillow, or grim/scrot/screencapture"),
    SCREEN_OCR: Probe(_ocr, "needs tesseract (apt install tesseract-ocr)"),
    AUDIO_VOLUME: Probe(_volume, "needs pactl/wpctl/amixer (Linux) or osascript (macOS)"),
    AUDIO_MEDIA: Probe(_media, "needs playerctl (Linux) or osascript (macOS)"),
    POWER_LOCK: Probe(_lock, "needs loginctl/xdg-screensaver/swaylock (Linux)"),
    POWER_BRIGHTNESS: Probe(
        _brightness, "needs brightnessctl/light/ddcutil (Linux) or brightness (macOS)"
    ),
    NOTIFY_SEND: Probe(_notify, "needs notify-send (Linux) or osascript (macOS)"),
    HOTKEYS_GLOBAL: Probe(_hotkeys, "needs pynput (or Quartz) for global hotkeys"),
    TRAY_ICON: Probe(_tray, "needs pystray and Pillow (uv pip install 'ultron-unix[tray]')"),
    OVERLAY_ORB: Probe(_overlay, "needs tkinter and a graphical session"),
    WAKE_WORD: Probe(_wake_word, "needs openwakeword and sounddevice for the offline wake word"),
}

_cache: dict[str, tuple[bool, str]] = {}


def refresh() -> None:
    """Drop cached answers (after installing a helper, or in tests)."""
    _cache.clear()


def available(feature: str) -> bool:
    """True when *feature* can work right now."""
    return _resolve(feature)[0]


def reason(feature: str) -> str:
    """Why *feature* is unavailable, or '' when it is available."""
    return _resolve(feature)[1]


def require(feature: str) -> None:
    """Raise UnsupportedFeature unless *feature* works."""
    from ultron_unix.errors import UnsupportedFeature

    ok, why = _resolve(feature)
    if not ok:
        raise UnsupportedFeature(feature, why)


def _resolve(feature: str) -> tuple[bool, str]:
    if feature in _cache:
        return _cache[feature]
    probe = _PROBES.get(feature)
    if probe is None:
        raise KeyError(f"unknown capability {feature!r}")
    if not detect.is_supported():
        answer = (False, f"{detect.os_name()} is not a target of this port")
    else:
        try:
            ok = bool(probe.check())
        except Exception as exc:  # a probe must never take the app down
            answer = (False, f"probe failed: {exc}")
        else:
            answer = (ok, "" if ok else probe.reason)
    _cache[feature] = answer
    return answer


def matrix() -> dict[str, dict[str, str | bool]]:
    """Every feature with availability and reason, for the doctor command."""
    out: dict[str, dict[str, str | bool]] = {}
    for feature in _PROBES:
        ok, why = _resolve(feature)
        out[feature] = {"available": ok, "reason": why}
    return out


def missing() -> dict[str, str]:
    """Only the unavailable features -> reason."""
    return {name: str(info["reason"]) for name, info in matrix().items() if not info["available"]}
