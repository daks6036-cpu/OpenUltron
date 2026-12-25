"""App-usage tracker for Linux and macOS ("what apps did I use today?").

Every 5 s, records which app is in the foreground, unless the user has been
idle for 2+ minutes. Only app names are stored (never window titles: they can
hold email subjects or document names that would then reach the cloud model).
Data stays in the config directory as ``app_usage.db``: seconds per app per day.

Drop-in for ``ultron.server.app_tracker``; upstream's ``start()`` refused to run
off Windows, this one samples any graphical session.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import date, timedelta
from typing import Any

from ultron_unix import paths, proc, windows

logger = logging.getLogger(__name__)

DB_PATH = paths.config_dir() / "app_usage.db"
INTERVAL_S = 5
IDLE_LIMIT_S = 120

# Friendly names for common executables; anything else is title-cased.
_NAMES = {
    "msedge": "Microsoft Edge",
    "chrome": "Google Chrome",
    "google-chrome": "Google Chrome",
    "google-chrome-stable": "Google Chrome",
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "firefox": "Firefox",
    "firefox-bin": "Firefox",
    "brave": "Brave",
    "brave-browser": "Brave",
    "code": "VS Code",
    "cursor": "Cursor",
    "devenv": "Visual Studio",
    "idea64": "IntelliJ IDEA",
    "pycharm64": "PyCharm",
    "windowsterminal": "Windows Terminal",
    "gnome-terminal-": "Terminal",
    "gnome-terminal": "Terminal",
    "konsole": "Konsole",
    "alacritty": "Alacritty",
    "kitty": "Kitty",
    "wezterm": "WezTerm",
    "foot": "Foot",
    "terminal": "Terminal",
    "iterm2": "iTerm",
    "cmd": "Command Prompt",
    "powershell": "PowerShell",
    "pwsh": "PowerShell",
    "bash": "Terminal",
    "zsh": "Terminal",
    "explorer": "File Explorer",
    "nautilus": "Files",
    "dolphin": "Dolphin",
    "thunar": "Thunar",
    "nemo": "Files",
    "finder": "Finder",
    "claude": "Claude",
    "winword": "Word",
    "excel": "Excel",
    "powerpnt": "PowerPoint",
    "outlook": "Outlook",
    "thunderbird": "Thunderbird",
    "onenote": "OneNote",
    "teams": "Microsoft Teams",
    "ms-teams": "Microsoft Teams",
    "telegram": "Telegram",
    "telegram-desktop": "Telegram",
    "whatsapp": "WhatsApp",
    "spotify": "Spotify",
    "vlc": "VLC",
    "mpv": "mpv",
    "notepad": "Notepad",
    "gedit": "Text Editor",
    "gnome-text-editor": "Text Editor",
    "kate": "Kate",
    "unity": "Unity",
    "slack": "Slack",
    "discord": "Discord",
    "zoom": "Zoom",
    "obs64": "OBS Studio",
    "obs": "OBS Studio",
    "photoshop": "Photoshop",
    "afterfx": "After Effects",
    "premiere": "Premiere Pro",
    "libreoffice-writer": "LibreOffice Writer",
    "libreoffice-calc": "LibreOffice Calc",
    "safari": "Safari",
    "notes": "Notes",
    "music": "Music",
    "preview": "Preview",
}
_IGNORE = {
    "lockapp",
    "searchhost",
    "shellexperiencehost",
    "startmenuexperiencehost",
    "applicationframehost",
    "gnome-shell",
    "plasmashell",
    "kwin_x11",
    "kwin_wayland",
    "mutter",
    "sway",
    "hyprland",
    "xfwm4",
    "dock",
    "windowserver",
    "loginwindow",
}

_started = False
_lock = threading.Lock()
_current = ""


def _db() -> sqlite3.Connection:
    paths.ensure(DB_PATH.parent)
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.execute(
        "CREATE TABLE IF NOT EXISTS usage "
        "(day TEXT, app TEXT, seconds INTEGER, PRIMARY KEY (day, app))"
    )
    return con


def _friendly(exe: str) -> str:
    key = exe.lower().removesuffix(".exe")
    return _NAMES.get(key, key.replace("_", " ").replace("-", " ").title())


def _foreground_app() -> str | None:
    """Friendly name of the foreground app, or None if idle/locked/unknown."""
    idle = proc.idle_seconds()
    if idle is not None and idle > IDLE_LIMIT_S:
        return None
    try:
        window = windows.active()
    except Exception:
        logger.debug("no window backend for foreground sampling", exc_info=True)
        return None
    if window is None:
        return None
    app = (window.app or window.title or "").strip()
    if not app:
        return None
    if app.lower() in _IGNORE:
        return None
    return _friendly(app)


def _loop() -> None:
    global _current
    con = _db()
    while True:
        try:
            app = _foreground_app()
            _current = app or ""
            if app:
                con.execute(
                    "INSERT INTO usage VALUES (?, ?, ?) "
                    "ON CONFLICT(day, app) DO UPDATE SET seconds = seconds + ?",
                    (date.today().isoformat(), app, INTERVAL_S, INTERVAL_S),
                )
                con.commit()
        except Exception:
            logger.debug("App tracker sample failed", exc_info=True)
        time.sleep(INTERVAL_S)


def start() -> None:
    """Start the background sampler once (any graphical session)."""
    global _started
    with _lock:
        if _started:
            return
        from ultron_unix import detect

        if detect.session() == detect.HEADLESS:
            return
        _started = True
    threading.Thread(target=_loop, name="ultron-app-tracker", daemon=True).start()


def usage(day: str = "today", top: int = 10) -> dict[str, Any]:
    """Minutes per app for 'today', 'yesterday' or an ISO date (YYYY-MM-DD)."""
    resolved = {"today": date.today(), "yesterday": date.today() - timedelta(days=1)}.get(
        str(day).lower().strip()
    )
    if resolved is None:
        try:
            resolved = date.fromisoformat(str(day).strip())
        except ValueError:
            resolved = date.today()
    with _db() as con:
        rows = con.execute(
            "SELECT app, seconds FROM usage WHERE day = ? ORDER BY seconds DESC LIMIT ?",
            (resolved.isoformat(), max(1, min(int(top or 10), 30))),
        ).fetchall()
        total = con.execute(
            "SELECT COALESCE(SUM(seconds), 0) FROM usage WHERE day = ?",
            (resolved.isoformat(),),
        ).fetchone()[0]
    return {
        "day": resolved.isoformat(),
        "total_minutes": round(total / 60),
        "apps": [{"app": app, "minutes": round(seconds / 60, 1)} for app, seconds in rows],
        "current_app": _current or None,
    }
