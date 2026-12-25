"""Ultron PC control for Linux and macOS: open/close apps, system status, temp
cleanup, startup apps.

Drop-in for ``ultron.server.pc_control``. The logic and the safety model are
unchanged (OWASP LLM06): read-only and low-risk actions run directly, anything
that closes or deletes is only *prepared* as ``{"confirm": ...}`` and run by
``execute()`` after the user says yes. Only the platform calls differ — .desktop
entries instead of Start Menu shortcuts, XDG/systemd/LaunchAgents instead of
``winreg``.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ultron_unix import apps, cleanup, detect, paths, proc, startup, windows

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Open/launch an app on the user's computer by name (e.g. Firefox, Chrome, Files, VS Code, Spotify, Calculator, Settings).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_website",
            "description": (
                "Open a website in the USER'S OWN everyday browser (where they are signed in), or search "
                "Google when given plain words. To read or click on that page afterwards, use desktop_elements and "
                "desktop_click with the browser's app name. Never call this again for a site already open."
            ),
            "parameters": {
                "type": "object",
                "properties": {"url_or_search": {"type": "string"}},
                "required": ["url_or_search"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_status",
            "description": "Current CPU, RAM and disk usage plus the apps using the most memory.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Close a running app by name (asks the user to confirm first; unsaved work may be lost).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clean_temp_files",
            "description": "Free disk space by deleting temporary files older than a day (shows the size and asks the user to confirm first).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "startup_apps",
            "description": "List apps that start automatically with the desktop session and whether each is enabled.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_startup_app",
            "description": "Enable or disable an app starting with the desktop session (asks the user to confirm first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["name", "enabled"],
            },
        },
    },
]
NAMES = {tool["function"]["name"] for tool in TOOLS}

# site -> when open_website last opened it (the tab may not have painted yet).
_OPENED: dict[str, float] = {}

_SESSION = "macOS" if detect.is_macos() else "Linux"

# Never offered for closing: killing these breaks the session or Ultron itself.
_PROTECTED = {
    "systemd",
    "init",
    "kernel_task",
    "launchd",
    "launchservicesd",
    "windowserver",
    "loginwindow",
    "dock",
    "finder",
    "xfce4-panel",
    "gnome-shell",
    "plasmashell",
    "kwin_x11",
    "kwin_wayland",
    "sway",
    "hyprland",
    "Xorg",
    "Xwayland",
    "dbus-daemon",
    "pipewire",
    "wireplumber",
    "pulseaudio",
    "python",
    "python3",
    "node",
    "uv",
    "ollama",
    "llama-server",
    "ultron",
    "mdworker",
    "mds",
    "mds_stores",
}

# Friendly command names -> what actually launches, per desktop.
_ALIASES_LINUX = {
    "chrome": "google-chrome",
    "google chrome": "google-chrome",
    "chromium": "chromium",
    "edge": "microsoft-edge",
    "firefox": "firefox",
    "files": "nautilus",
    "file manager": "nautilus",
    "file explorer": "nautilus",
    "explorer": "nautilus",
    "terminal": "x-terminal-emulator",
    "settings": "gnome-control-center",
    "calculator": "gnome-calculator",
    "text editor": "gnome-text-editor",
    "editor": "gnome-text-editor",
    "notepad": "gnome-text-editor",
    "screenshot": "gnome-screenshot",
    "task manager": "gnome-system-monitor",
    "system monitor": "gnome-system-monitor",
}
_ALIASES_MACOS = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "safari": "Safari",
    "files": "Finder",
    "file explorer": "Finder",
    "finder": "Finder",
    "terminal": "Terminal",
    "settings": "System Settings",
    "system preferences": "System Settings",
    "calculator": "Calculator",
    "notes": "Notes",
    "textedit": "TextEdit",
    "music": "Music",
    "photos": "Photos",
}
_ALIASES = _ALIASES_MACOS if detect.is_macos() else _ALIASES_LINUX


# -- helpers -------------------------------------------------------------------


def _running(app: str) -> Any:
    """'app' if its window is already open, else None."""
    try:
        return windows.app_window(app)
    except Exception:
        return None


def _switch_to_tab(site: str) -> bool:
    try:
        return windows.switch_to_tab(site)
    except Exception:
        return False


def _showing(site: str) -> bool:
    """A window of the user's already shows this site, e.g. 'GitHub — Firefox'."""
    name = site.split(".")[0]
    if len(name) <= 2:
        return False
    try:
        return windows.find(app="", title=name) is not None
    except Exception:
        return False


def _app_dirs() -> list[Path]:
    """Where apps are installed on this desktop."""
    return paths.applications_dirs()


def _start_menu_shortcuts() -> dict[str, Path]:
    """App name (lower-case) -> the file that launches it.

    The Start Menu's equivalents: ``.desktop`` entries on Linux, ``.app``
    bundles on macOS.
    """
    found: dict[str, Path] = {}
    for app in apps.list_apps():
        found.setdefault(app.name.lower(), app.path)
        for alias in app.aliases:
            found.setdefault(alias, app.path)
    return found


def _match_processes(name: str) -> list[Any]:
    """Running user apps whose exe or friendly name matches *name*."""
    import psutil

    want = name.lower().strip().removesuffix(".exe")
    targets = {want, _ALIASES.get(want, want)}
    try:
        from ultron_unix.compat.app_tracker import _NAMES as FRIENDLY

        targets |= {exe for exe, label in FRIENDLY.items() if want in label.lower()}
    except Exception:  # pragma: no cover - app_tracker is right next door
        pass
    matched = []
    for process in psutil.process_iter(["name", "username"]):
        exe = (process.info.get("name") or "").lower().removesuffix(".exe")
        if (
            not exe
            or exe in {item.lower() for item in _PROTECTED}
            or not process.info.get("username")
        ):
            continue
        if exe in targets or (len(want) >= 4 and want in exe):
            matched.append(process)
    return matched


def _temp_dirs() -> list[Path]:
    """Temp directories eligible for cleanup (upstream helper name)."""
    return cleanup.temp_dirs()


def _startup_entries() -> list[dict[str, Any]]:
    """Startup entries as plain dicts, upstream's shape."""
    return [
        {
            "name": entry.name,
            "enabled": entry.enabled,
            "scope": entry.scope.upper(),
            "kind": entry.kind,
        }
        for entry in startup.entries()
    ]


def _clean_target(target: str) -> str:
    """'the Edge browser', 'Calculator app' -> 'edge', 'calculator'."""
    return re.sub(r"^(the|my)\s+|\s+(browser|app|application|program)$", "", target.lower()).strip()


# -- tools (called by the brain) ------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    """Run a tool. Returns a result, or {"confirm": text, "action": ..., "args": ...}."""
    if name == "open_app":
        target = str(args.get("name", "")).strip()
        key = _clean_target(target)
        if not re.search(r"\bnew\b|\banother\b", said, re.I) and _running(key):
            try:
                window = windows.find(app=key)
                if window:
                    windows.focus(window)
            except Exception:
                pass
            return f"{target} was already open; I brought it to the front."

        app = apps.find(_ALIASES.get(key, key)) or apps.find(key)
        if app is not None:
            try:
                if detect.is_macos() and not app.path.exists():
                    app = None
            except OSError:
                pass
        if app is not None:
            try:
                app.launch()
            except Exception as exc:
                return f"I found {app.name} but couldn't start it: {exc}."
            return f"Opened {app.name}."

        # A plain command on PATH (e.g. 'code', 'gnome-calculator').
        from ultron_unix import shell

        command = _ALIASES.get(key, key)
        if command in _ALIASES.values() or shell.has(command):
            try:
                shell.spawn([command])
            except OSError:
                pass
            else:
                return f"Opened {target}."
        return f"I couldn't find an app called {target} on this {_SESSION} desktop."

    if name == "open_website":
        raw = str(args.get("url_or_search", "")).strip()[:300]
        if not raw:
            return "Nothing to open."
        looks_url = "." in raw.split()[0] and " " not in raw
        if not looks_url:
            apps.open_url(apps.search_url(raw))
            return f"Searching Google for {raw}."
        # An explicit scheme other than http(s) is never "prefixed" into a web
        # URL: upstream turned "ftp://host/x" into "https://ftp://host/x", which
        # silently opened a different host than the caller asked for.
        if "://" in raw and not raw.lower().startswith(("http://", "https://")):
            return "That isn't a web address I can open."
        url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        host = (urlparse(url).hostname or "").lower()
        if urlparse(url).scheme not in ("http", "https") or not host:
            return "That isn't a web address I can open."
        base = host.removeprefix("www.")
        if urlparse(url).path in ("", "/") and _switch_to_tab(base):
            return f"{host} was already open; I switched to its tab."
        if time.monotonic() - _OPENED.get(base, -1e9) < 180 or _showing(base):
            return (
                f"{host} is already open in the user's browser. Use desktop_elements and "
                "desktop_click with the browser's app name to read or click on it."
            )
        if base.split(".")[0] in said.lower() or base in said.lower():
            apps.open_url(url)
            _OPENED[base] = time.monotonic()
            return f"Opened {host}."
        # Not named by the user: could be injected (data exfiltration via URL).
        return {
            "confirm": f"I'd like to open {host}. Say yes to open it, or cancel.",
            "action": "open_url",
            "args": {"url": url},
        }

    if name == "system_status":
        status = proc.system_status()
        return {
            "cpu_pct": status["cpu_pct"],
            "ram_used_pct": status["ram_used_pct"],
            "ram_free_gb": status["ram_free_gb"],
            "disk_free_gb": status["disk_free_gb"],
            "disk_used_pct": status["disk_used_pct"],
            "top_apps_by_memory": status["top_apps_by_memory"],
        }

    if name == "close_app":
        target = str(args.get("name", "")).strip()
        procs = _match_processes(target)
        if not procs:
            return f"{target} isn't running (or it's a protected system app I won't close)."
        exe = (procs[0].info.get("name") or target).removesuffix(".exe")
        return {
            "confirm": f"I'm about to close {exe} ({len(procs)} process{'es' if len(procs) > 1 else ''}). "
            "Unsaved work there may be lost. Say yes to close it, or cancel.",
            "action": "close_app",
            "args": {"name": target},
        }

    if name == "clean_temp_files":
        total, count = cleanup.measure(older_than_hours=24)
        if not count:
            return "There are no old temp files to clean."
        return {
            "confirm": f"I can delete {count} temp files older than a day, freeing about {total / 2**20:.0f} MB. "
            "Say yes to clean them, or cancel.",
            "action": "clean_temp",
            "args": {},
        }

    if name == "startup_apps":
        return {"startup_apps": _startup_entries()}

    if name == "set_startup_app":
        target = str(args.get("name", "")).strip().lower()
        enable = bool(args.get("enabled"))
        hit = next(
            (entry for entry in startup.entries() if target and target in entry.name.lower()), None
        )
        if hit is None:
            return f"No startup app matches {target}."
        if hit.scope == startup.SYSTEM and hit.kind == startup.SYSTEMD:
            return (
                f"{hit.name} is a system unit; changing it needs administrator rights, "
                "so use your distribution's service manager."
            )
        verb = "enable" if enable else "disable"
        return {
            "confirm": f"I'm about to {verb} {hit.name} starting with your session. Say yes to confirm, or cancel.",
            "action": "set_startup",
            "args": {"name": hit.name, "enabled": enable},
        }

    return f"Unknown PC tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Run a user-approved action prepared by run()."""
    if action == "open_url":
        apps.open_url(args["url"])
        return f"Opened {urlparse(args['url']).hostname}."

    if action == "close_app":
        procs = _match_processes(args["name"])
        alive = proc.terminate(procs, timeout=5)
        return (
            f"Closed {args['name']}."
            if not alive
            else f"Asked {args['name']} to close; {len(alive)} process(es) are still running."
        )

    if action == "clean_temp":
        freed, deleted = cleanup.clean(older_than_hours=24)
        return (
            f"Done. Deleted {deleted} temp files and freed about {freed / 2**20:.0f} MB. "
            "Files in use were skipped."
        )

    if action == "set_startup":
        ok, message = startup.set_enabled(args["name"], bool(args["enabled"]))
        if not ok:
            return message
        return message

    return f"Unknown action {action}"
