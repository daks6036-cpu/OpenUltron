"""Lock the screen, sleep, and set display brightness."""

from __future__ import annotations

from ultron_unix import detect, shell
from ultron_unix.errors import CommandMissing, UnsupportedFeature


def lock() -> bool:
    """Lock the session."""
    if detect.is_macos():
        # Ctrl+Cmd+Q is the macOS lock shortcut.
        from ultron_unix import quartz

        quartz.press_combo("ctrl+cmd+q")
        return True
    for argv in (
        ["loginctl", "lock-session"],
        ["xdg-screensaver", "lock"],
        ["swaylock"],
        ["hyprlock"],
        ["dm-tool", "lock"],
        ["gnome-screensaver-command", "-l"],
    ):
        if shell.has(argv[0]) and shell.run(argv, timeout=8).ok:
            return True
    raise UnsupportedFeature(
        "power.lock", "no lock helper answered (try loginctl or xdg-screensaver)"
    )


def sleep() -> bool:
    if detect.is_macos():
        return shell.run(["pmset", "sleepnow"], timeout=10).ok
    if shell.has("systemctl"):
        return shell.run(["systemctl", "suspend"], timeout=15).ok
    raise CommandMissing("systemctl", "suspending needs systemd (systemctl suspend)")


def restart(delay_s: int = 5) -> bool:
    """Restart the machine *delay_s* seconds from now (nothing else gets the chance)."""
    if detect.is_macos():
        return shell.run(
            ["osascript", "-e", 'tell app "System Events" to restart'],
            timeout=10,
        ).ok
    if shell.has("systemctl"):
        return shell.run(["systemctl", "--no-wall", "reboot"], timeout=10).ok
    raise CommandMissing("systemctl", "restarting needs systemd (systemctl reboot)")


def shutdown(delay_s: int = 5) -> bool:
    """Power the machine off *delay_s* seconds from now."""
    if detect.is_macos():
        return shell.run(
            ["osascript", "-e", 'tell app "System Events" to shut down'],
            timeout=10,
        ).ok
    if shell.has("systemctl"):
        return shell.run(["systemctl", "--no-wall", "poweroff"], timeout=10).ok
    raise CommandMissing("systemctl", "shutting down needs systemd (systemctl poweroff)")


def _brightness_tool() -> str | None:
    for name in ("brightnessctl", "light", "brightness", "ddcutil"):
        if shell.has(name):
            return name
    return None


def get_brightness() -> int | None:
    """Display brightness 0-100, or None when it cannot be read."""
    if detect.is_macos():
        result = shell.run(["brightness", "-l"], timeout=5)  # brew install brightness
        if result.ok:
            for line in result.lines():
                if "brightness" in line.lower():
                    try:
                        return round(float(line.split()[-1]) * 100)
                    except (ValueError, IndexError):
                        continue
        return None
    tool = _brightness_tool()
    if tool is None:
        return None
    if tool == "brightnessctl":
        current = shell.run(["brightnessctl", "get"], timeout=5)
        maximum = shell.run(["brightnessctl", "max"], timeout=5)
        if (
            current.ok
            and maximum.ok
            and current.out.strip().isdigit()
            and maximum.out.strip().isdigit()
        ):
            return round(int(current.out.strip()) / max(1, int(maximum.out.strip())) * 100)
        return None
    if tool == "light":
        result = shell.run(["light", "-G"], timeout=5)  # percentage, not raw
        if result.ok and result.out.strip().isdigit():
            return int(result.out.strip())
        return None
    result = shell.run(["ddcutil", "getvcp", "10"], timeout=10)
    if result.ok:
        import re

        match = re.search(r"current value\s*=\s*(\d+)", result.out)
        if match:
            return int(match.group(1))
    return None


def set_brightness(percent: int) -> int:
    """Set display brightness; returns the clamped value applied."""
    level = max(1, min(100, int(percent)))
    if detect.is_macos():
        if shell.has("brightness"):
            shell.run(["brightness", f"{level / 100:.2f}"], timeout=5)
            return level
        raise CommandMissing(
            "brightness", "brew install brightness (or use the Control Center slider)"
        )
    tool = _brightness_tool()
    if tool is None:
        raise CommandMissing(
            "brightnessctl", "install brightnessctl (or light/ddcutil) for brightness control"
        )
    if tool == "brightnessctl":
        shell.run(["brightnessctl", "-s", f"{level}%"], timeout=5)
    elif tool == "light":
        shell.run(["light", "-S", str(level)], timeout=5)
    else:
        shell.run(["ddcutil", "setvcp", "10", str(level)], timeout=10)
    return level
