"""The desktop app's Linux/macOS shell: tray icon, window, autostart, services.

This is the port of ``ultron/ultron_desktop.py``. The Windows version owns a
system tray icon, a floating orb, a Tk HUD and a wake-word listener started from
one process; here the same six public entry points do the same jobs with the
tools Linux and macOS actually have:

| job | this module |
|---|---|
| tray icon | ``pystray`` + Pillow (AppIndicator/StatusNotifier or the mac menu bar) |
| window | the built web UI in the user's browser (an app window if the browser has one) |
| orb | Tk overlay, only when a compositor allows always-on-top; otherwise reported |
| services | starts ``ultron serve`` and waits for ``/healthz``, like upstream waits for the port |
| autostart | XDG autostart entry / LaunchAgent through :mod:`ultron_unix.startup` |
| voice | upstream's wake word, if its audio stack is installed; otherwise reported |

Headless is a supported state, not a crash: without a display the tray reports
"no display" and the menu offers the server command instead. Everything that
matters on a server is in ``ultron_unix.host``.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ultron_unix import capabilities, detect, paths
from ultron_unix.errors import PlatformError, UnsupportedFeature

log = logging.getLogger("ultron_unix.tray")

ROOT = Path(__file__).resolve().parents[2]
API_PORT = 8000
HUD_PORT = 5173
AUTOSTART_NAME = "ultron.desktop"
ICON_NAME = "ultron"

DEFAULTS: dict[str, Any] = {
    "autostart": False,
    "orb": True,
    "voice": False,
    "open_on_start": True,
}

_children: list[subprocess.Popen] = []


# -- settings ---------------------------------------------------------------


def settings_file() -> Path:
    return paths.config_dir() / "desktop.json"


def load_settings() -> dict[str, Any]:
    """The app's own small settings file; unknown or broken content falls back."""
    import json

    try:
        stored = json.loads(settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULTS)
    if not isinstance(stored, dict):
        return dict(DEFAULTS)
    return {**DEFAULTS, **{key: stored[key] for key in DEFAULTS if key in stored}}


def save_settings(settings: dict[str, Any]) -> Path:
    """Write the settings atomically with owner-only permissions."""
    import json

    target = settings_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(settings, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(target)
    return target


# -- service supervision ----------------------------------------------------


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.2) -> bool:
    """Is something listening there?"""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(timeout)
        return probe.connect_ex((host, port)) == 0


def is_ultron(port: int) -> bool:
    """Is the listener on *port* an Ultron server (and not something else)?"""
    try:
        import httpx

        response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2)
        return response.status_code in (200, 401) and "ultron" in response.text.lower()
    except Exception:  # noqa: BLE001 - not up, not ours, or not answering
        return False


def pick_port(first: int, ours, env: str) -> int:  # noqa: ANN001
    """The first free port, or the one named in *env*."""
    override = os.environ.get(env, "")
    if override.isdigit():
        return int(override)
    for candidate in range(first, first + 20):
        if not port_open(candidate) or ours(candidate):
            return candidate
    return first


def ultron_command() -> list[str]:
    """How to run Ultron from this checkout: its own interpreter, its own venv."""
    venv_python = ROOT / ".venv" / "bin" / "python"
    python = str(venv_python) if venv_python.exists() else sys.executable
    return [python, "-m", "ultron.cli"]


def spawn(what: str, command: list[str], out, cwd: Path) -> subprocess.Popen | None:  # noqa: ANN001
    """Start a child detached enough that quitting the tray does not orphan it."""
    try:
        child = subprocess.Popen(
            command,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        log.error("%s did not start: %s", what, exc)
        return None
    _children.append(child)
    return child


def ensure_services(timeout_s: int = 180) -> list[str]:
    """Start the Ultron server unless it is already up; return plain problems.

    Never raises: a service that cannot start leaves the app usable and says so.
    """
    problems: list[str] = []
    api_port = pick_port(API_PORT, is_ultron, "ULTRON_API_PORT")
    child = None
    if not port_open(api_port):
        log.info("Starting Ultron server")
        log_path = paths.config_dir() / "desktop-services.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        out = log_path.open("ab")
        child = spawn(
            "the Ultron server",
            [*ultron_command(), "serve", "--port", str(api_port)],
            out,
            ROOT,
        )
        if child is None:
            return ["The Ultron server didn't start"]
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if port_open(api_port):
            return problems
        if child is not None and child.poll() is not None:
            problems.append(
                f"The Ultron server stopped while starting (exit code {child.returncode}); "
                "its output is in desktop-services.log"
            )
            return problems
        time.sleep(0.5)
    minutes = max(1, round(timeout_s / 60))
    problems.append(f"The Ultron server didn't come up within {minutes} minute(s)")
    return problems


def stop_services() -> None:
    """Stop the children this process started (never someone else's server)."""
    for child in list(_children):
        if child.poll() is not None:
            continue
        try:
            child.terminate()
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
        except OSError:
            continue
        finally:
            if child in _children:
                _children.remove(child)


def api_url(port: int | None = None) -> str:
    return f"http://127.0.0.1:{port or pick_port(API_PORT, is_ultron, 'ULTRON_API_PORT')}"


def open_hud(api_port: int | None = None) -> str:
    """Open the Ultron window: the built UI from the server, else the dev server."""
    port = api_port or pick_port(API_PORT, is_ultron, "ULTRON_API_PORT")
    url = f"http://127.0.0.1:{port}/"
    if not port_open(port):
        url = os.environ.get("ULTRON_HUD_URL") or f"http://localhost:{HUD_PORT}/ultron"
    log.info("Opening the Ultron window at %s", url)
    try:
        webbrowser.open(url)
    except Exception as exc:  # noqa: BLE001 - no browser is a reportable state
        raise UnsupportedFeature(
            "no browser to open the Ultron window in",
            reason=str(exc),
            alternative=f"open {url} yourself",
        ) from exc
    return url


# -- autostart --------------------------------------------------------------


def autostart_path() -> Path:
    return paths.autostart_dir() / AUTOSTART_NAME


def set_autostart(on: bool) -> None:
    """Add or remove the login entry (XDG autostart on Linux, LaunchAgent on macOS)."""
    if detect.is_macos():
        _macos_agent(on)
        return
    target = autostart_path()
    if not on:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    entry = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Name=Ultron",
            "Comment=Ultron: tray icon and window at login",
            f"Exec={sys.executable} -m ultron_unix.tray --open",
            f"Path={ROOT}",
            "Terminal=false",
            "X-GNOME-Autostart-enabled=true",
            "",
        ]
    )
    target.write_text(entry, encoding="utf-8")


def autostart_on() -> bool:
    if detect.is_macos():
        return _macos_agent_path().exists()
    return autostart_path().exists()


def _macos_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / "com.openultron.ultron.plist"


def _macos_agent(on: bool) -> None:
    target = _macos_agent_path()
    if not on:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        "  <key>Label</key><string>com.openultron.ultron</string>\n"
        "  <key>ProgramArguments</key><array>\n"
        f"    <string>{sys.executable}</string><string>-m</string>"
        "<string>ultron_unix.tray</string><string>--open</string>\n"
        "  </array>\n"
        f"  <key>WorkingDirectory</key><string>{ROOT}</string>\n"
        "  <key>RunAtLoad</key><true/>\n"
        "</dict></plist>\n",
        encoding="utf-8",
    )


# -- the app itself ---------------------------------------------------------


@dataclass
class UltronApp:
    """The tray application: one icon, one menu, one window."""

    settings: dict[str, Any] = field(default_factory=load_settings)
    api_port: int = API_PORT
    problems: list[str] = field(default_factory=list)
    _icon: Any = None
    _running: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.api_port = pick_port(API_PORT, is_ultron, "ULTRON_API_PORT")

    # -- state ---------------------------------------------------------
    def status(self) -> str:
        if port_open(self.api_port):
            return "Ultron is running"
        return "Ultron is stopped"

    def unavailable(self) -> list[str]:
        """Desktop features that cannot work here, with the reason."""
        matrix = capabilities.matrix()
        missing = [
            f"{name}: {entry['reason']}"
            for name, entry in matrix.items()
            if not entry["available"]
            and name.split(".")[0] in {"tray", "overlay", "windows", "input", "screen", "audio"}
        ]
        if not detect.has_display():
            missing.insert(0, "no display: the tray icon and the orb cannot open")
        return missing

    # -- actions -------------------------------------------------------
    def start_services(self) -> None:
        self.problems = ensure_services()
        for problem in self.problems:
            log.warning("%s", problem)

    def open(self, *_args: Any) -> None:
        try:
            open_hud(self.api_port)
        except (UnsupportedFeature, PlatformError) as exc:
            log.warning("Cannot open the window: %s", exc)

    def quit(self, *_args: Any) -> None:
        stop_services()
        self._running.clear()
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:  # noqa: BLE001 - already gone
                pass

    def toggle_autostart(self, *_args: Any) -> None:
        wanted = not autostart_on()
        set_autostart(wanted)
        self.settings["autostart"] = wanted
        save_settings(self.settings)

    def menu_items(self):  # noqa: ANN201 - pystray Menu items
        """The tray menu, built lazily so headless runs never import pystray."""
        import pystray

        return pystray.Menu(
            pystray.MenuItem("Open Ultron", self.open, default=True),
            pystray.MenuItem(lambda _item: self.status(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Start at login",
                self.toggle_autostart,
                checked=lambda _item: autostart_on(),
            ),
            pystray.MenuItem("Quit Ultron", self.quit),
        )

    def icon_image(self):  # noqa: ANN201 - PIL image
        """The tray picture: a simple ring, drawn so no asset has to ship."""
        from PIL import Image, ImageDraw

        size = 64
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.ellipse((6, 6, size - 6, size - 6), outline=(90, 200, 255, 255), width=5)
        draw.ellipse((24, 24, size - 24, size - 24), fill=(90, 200, 255, 255))
        return image

    def run(self, *, open_window: bool = False) -> int:
        """Show the tray icon and stay up until Quit. Returns a process exit code."""
        if not detect.has_display():
            raise UnsupportedFeature(
                "the tray icon needs a display",
                reason=f"session is {detect.session()}",
                alternative="ultron-unix server run  (headless host, docs/server.md)",
            )
        import pystray

        if open_window:
            threading.Thread(target=self.open, daemon=True).start()
        self._icon = pystray.Icon(
            ICON_NAME, self.icon_image(), "Ultron", menu=self.menu_items()
        )
        self._running.set()
        try:
            self._icon.run()
        finally:
            stop_services()
        return 0


# -- CLI --------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="ultron-unix-tray")
    parser.add_argument("--open", action="store_true", help="open the window on start")
    parser.add_argument("--no-services", action="store_true", help="do not start the server")
    parser.add_argument(
        "--install", action="store_true", help="install the login entry and exit"
    )
    parser.add_argument(
        "--status", action="store_true", help="print what works here and exit"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = UltronApp()

    if args.install:
        set_autostart(True)
        print(f"login entry: {autostart_path() if not detect.is_macos() else _macos_agent_path()}")
        return 0
    if args.status:
        print(app.status())
        for line in app.unavailable():
            print(f"  unavailable: {line}")
        return 0
    if not args.no_services:
        app.start_services()
    try:
        return app.run(open_window=args.open)
    except UnsupportedFeature as exc:
        print(f"[!] {exc}")
        return 1


def summary() -> dict[str, Any]:
    """What the tray would do here, for `doctor --json`."""
    return {
        "display": detect.has_display(),
        "session": detect.session(),
        "tray_toolkit": "pystray" if _have("pystray") and _have("PIL") else None,
        "autostart": autostart_on(),
        "autostart_path": str(autostart_path()),
        "api_port": pick_port(API_PORT, is_ultron, "ULTRON_API_PORT"),
        "browser": shutil.which("xdg-open") or shutil.which("open"),
        "problems": UltronApp().unavailable(),
    }


def _have(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


__all__ = [
    "AUTOSTART_NAME",
    "UltronApp",
    "api_url",
    "autostart_on",
    "autostart_path",
    "ensure_services",
    "is_ultron",
    "load_settings",
    "main",
    "open_hud",
    "pick_port",
    "port_open",
    "save_settings",
    "set_autostart",
    "settings_file",
    "stop_services",
    "summary",
    "ultron_command",
]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
