"""Desktop notifications."""

from __future__ import annotations

from ultron_unix import detect, shell


def send(title: str, body: str = "", *, urgency: str = "normal") -> bool:
    """Show a desktop notification. False when the desktop has no notifier."""
    if detect.is_macos():
        script = f'display notification "{_escape(body)}" with title "{_escape(title)}"'
        return shell.run(["osascript", "-e", script], timeout=8).ok
    if shell.has("notify-send"):
        return shell.run(
            ["notify-send", "-u", urgency, "-a", "Ultron", "-i", "ultron", title, body],
            timeout=8,
        ).ok
    if shell.has("zenity"):
        return shell.run(["zenity", "--notification", "--text", f"{title}\n{body}"], timeout=8).ok
    return False


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
