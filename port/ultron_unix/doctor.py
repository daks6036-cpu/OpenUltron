"""``ultron-unix-doctor``: one screen that says what works here and why not.

Every degraded capability in the matrix comes with the reason and the fix, so a
bug report or a fresh install can be diagnosed without reading the source.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from typing import Any

from ultron_unix import capabilities, detect, paths

HELPERS = [
    ("wmctrl", "window list/focus on X11"),
    ("xdotool", "fallback input and window focus on X11"),
    ("xprop", "window titles without wmctrl"),
    ("swaymsg", "windows on sway/i3"),
    ("kdotool", "windows on KDE Plasma"),
    ("grim", "screenshots on Wayland"),
    ("scrot", "screenshots on X11"),
    ("tesseract", "reading words on screen"),
    ("notify-send", "desktop notifications"),
    ("pactl", "volume control"),
    ("playerctl", "media control"),
    ("brightnessctl", "screen brightness"),
    ("loginctl", "screen lock"),
    ("ydotool", "input on Wayland"),
    ("wtype", "typing on Wayland"),
    ("wl-copy", "clipboard on Wayland"),
    (
        "xclip",
        "clipboard on X11",
    ),
    ("systemctl", "user services and startup units"),
    ("osascript", "macOS scripting (windows, volume, notifications)"),
    ("screencapture", "screenshots on macOS"),
    ("launchctl", "LaunchAgents on macOS"),
]


def collect() -> dict[str, Any]:
    """Everything the doctor prints, as data."""
    return {
        "platform": detect.summary(),
        "tools": {
            name: {"present": shutil.which(name) is not None, "purpose": purpose}
            for name, purpose in HELPERS
        },
        "capabilities": capabilities.matrix(),
        "paths": {
            "config": str(paths.config_dir()),
            "data": str(paths.data_dir()),
            "cache": str(paths.cache_dir()),
            "state": str(paths.state_dir()),
            "autostart": str(paths.autostart_dir()),
        },
    }


def render(data: dict[str, Any]) -> str:
    """Human-readable report."""
    platform = data["platform"]
    lines = [
        "Ultron on Linux/macOS — platform report",
        "=" * 42,
        f"OS          : {platform['os']} ({platform['machine']})",
        f"Session     : {platform['session']}   desktop: {platform['desktop'] or 'unknown'}",
    ]
    if platform.get("distro"):
        name = platform["distro"].get("PRETTY_NAME") or platform["distro"].get("ID", "")
        lines.append(f"Distribution: {name}")
    if platform.get("macos_version"):
        lines.append(f"macOS       : {platform['macos_version']}")
    lines.append(f"Python      : {platform['python']}")

    lines += ["", "Capabilities", "-" * 42]
    for name, info in sorted(data["capabilities"].items()):
        mark = "yes" if info["available"] else "no "
        suffix = "" if info["available"] else f"  ({info['reason']})"
        lines.append(f"  [{mark}] {name}{suffix}")

    missing = [name for name, info in data["tools"].items() if not info["present"]]
    if missing:
        lines += ["", "Optional helper commands you could install", "-" * 42]
        for name in missing:
            lines.append(f"  {name:<14} {data['tools'][name]['purpose']}")

    lines += ["", "Paths", "-" * 42]
    for key, value in data["paths"].items():
        lines.append(f"  {key:<9} {value}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ultron-unix-doctor", description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--strict", action="store_true", help="exit 1 when a capability is missing")
    args = parser.parse_args(argv)

    data = collect()
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        print(render(data))
    if args.strict and any(not info["available"] for info in data["capabilities"].values()):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
