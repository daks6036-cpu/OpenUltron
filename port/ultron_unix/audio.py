"""Volume and media keys.

Windows used pycaw/WASAPI. Linux has pactl/wpctl/amixer, macOS has osascript;
this module picks one and keeps the same get/set/mute/media verbs.
"""

from __future__ import annotations

from ultron_unix import detect, shell
from ultron_unix.errors import CommandMissing, UnsupportedFeature


def _linux_tool() -> str | None:
    for name in ("pactl", "wpctl", "amixer"):
        if shell.has(name):
            return name
    return None


def available() -> bool:
    return shell.has("osascript") if detect.is_macos() else _linux_tool() is not None


def _require() -> str:
    if detect.is_macos():
        if not shell.has("osascript"):
            raise CommandMissing("osascript", "macOS ships it; check PATH")
        return "osascript"
    tool = _linux_tool()
    if tool is None:
        raise CommandMissing(
            "pactl", "install pulseaudio-utils, wireplumber (wpctl) or alsa-utils (amixer)"
        )
    return tool


def get_volume() -> int:
    """Master volume 0-100 (raises when unavailable)."""
    tool = _require()
    if tool == "osascript":
        result = shell.run(["osascript", "-e", "output volume of (get volume settings)"], timeout=5)
        return int(result.out.strip()) if result.ok and result.out.strip().isdigit() else 0
    if tool == "pactl":
        import re

        result = shell.run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], timeout=5)
        # "Volume: front-left: 32768 /  50% / -18.06 dB": take the percentage.
        match = re.search(r"(\d+)%", result.out)
        return min(100, int(match.group(1))) if match else 0
    if tool == "wpctl":
        result = shell.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=5)
        for chunk in result.out.split():
            try:
                return round(float(chunk) * 100)
            except ValueError:
                continue
        return 0
    result = shell.run(["amixer", "get", "Master"], timeout=5)
    for line in result.lines():
        if "%]" in line:
            digits = "".join(ch for ch in line.split("%]")[0].split("[")[-1] if ch.isdigit())
            if digits:
                return int(digits)
    return 0


def set_volume(percent: int) -> int:
    """Set master volume; returns the clamped value applied."""
    level = max(0, min(100, int(percent)))
    tool = _require()
    if tool == "osascript":
        shell.run(["osascript", "-e", f"set volume output volume {level}"], timeout=5)
    elif tool == "pactl":
        shell.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{level}%"], timeout=5)
    elif tool == "wpctl":
        shell.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{level / 100:.2f}"], timeout=5)
    else:
        shell.run(["amixer", "-q", "sset", "Master", f"{level}%"], timeout=5)
    return level


def step_volume(delta: int) -> int:
    """Nudge the volume by *delta* percentage points."""
    return set_volume(get_volume() + delta)


def muted() -> bool:
    tool = _require()
    if tool == "osascript":
        result = shell.run(["osascript", "-e", "output muted of (get volume settings)"], timeout=5)
        return result.out.strip().lower() == "true"
    if tool == "pactl":
        return (
            "yes" in shell.run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"], timeout=5).out.lower()
        )
    if tool == "wpctl":
        return (
            "[MUTED]" in shell.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=5).out
        )
    return "[off]" in shell.run(["amixer", "get", "Master"], timeout=5).out.lower()


def set_muted(mute: bool = True) -> None:
    tool = _require()
    if tool == "osascript":
        shell.run(
            ["osascript", "-e", f"set volume output muted {'true' if mute else 'false'}"], timeout=5
        )
    elif tool == "pactl":
        shell.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if mute else "0"], timeout=5)
    elif tool == "wpctl":
        shell.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if mute else "0"], timeout=5)
    else:
        shell.run(["amixer", "-q", "sset", "Master", "mute" if mute else "unmute"], timeout=5)


def toggle_mute() -> bool:
    state = not muted()
    set_muted(state)
    return state


# -- media ---------------------------------------------------------------


def media(action: str) -> str:
    """play, pause, play_pause, next, previous, stop. Returns a spoken phrase."""
    verb = action.strip().lower()
    if verb not in {"play", "pause", "play_pause", "toggle", "next", "previous", "prev", "stop"}:
        raise UnsupportedFeature("audio.media", f"unknown media action {action!r}")
    if detect.is_macos():
        return _media_macos(verb)
    if not shell.has("playerctl"):
        raise CommandMissing("playerctl", "install playerctl for media control on Linux")
    command = {
        "play": "play",
        "pause": "pause",
        "play_pause": "play-pause",
        "toggle": "play-pause",
        "next": "next",
        "previous": "previous",
        "prev": "previous",
        "stop": "stop",
    }[verb]
    result = shell.run(["playerctl", command], timeout=5)
    if not result.ok:
        return "Nothing seems to be playing."
    return {
        "play": "Playing.",
        "pause": "Paused.",
        "play_pause": "Done.",
        "next": "Next track.",
        "previous": "Previous track.",
        "stop": "Stopped.",
    }[verb]


def _media_macos(verb: str) -> str:
    if verb in {"next", "previous", "prev"}:
        key = "next track" if verb == "next" else "previous track"
        shell.run(["osascript", "-e", f'tell application "Music" to {key}'], timeout=8)
        return "Next track." if verb == "next" else "Previous track."
    state = "playpause" if verb in {"play_pause", "toggle", "stop"} else verb
    for app in ("Music", "Spotify"):
        result = shell.run(["osascript", "-e", f'tell application "{app}" to {state}'], timeout=8)
        if result.ok:
            return {"play": "Playing.", "pause": "Paused.", "playpause": "Done."}[state]
    return "Nothing seems to be playing."


def now_playing() -> str:
    """What the music app is playing, '' when nothing is."""
    if detect.is_macos():
        for app in ("Music", "Spotify"):
            result = shell.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "{app}" to get '
                    "{name of current track, artist of current track}",
                ],
                timeout=8,
            )
            if result.ok and result.out.strip():
                return " - ".join(
                    part.strip() for part in result.out.strip().split(",") if part.strip()
                )
        return ""
    if not shell.has("playerctl"):
        return ""
    result = shell.run(["playerctl", "metadata", "--format", "{{artist}} - {{title}}"], timeout=5)
    return result.out.strip() if result.ok else ""
