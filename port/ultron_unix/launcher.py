"""``start-ultron`` — the console launcher, ported from ``Start Ultron.cmd``.

Same job, same exit codes, same honesty about what is missing:

1. First start, or ``--setup``: the setup questions (skippable).
2. Checks: which AI is set up, whether Ollama is answering and has the models,
   whether this checkout can actually start. They only warn — Ultron starts
   without any of them, it just answers less well.
3. A copy already running: bring its window forward. A stuck one: offer to stop.
4. Start the desktop app (tray icon, orb, window) detached, and follow
   ``desktop.log`` until it is up, has failed, or takes too long.

Difference from Windows, on purpose:

* the shortcut is a freedesktop ``.desktop`` entry (and a LaunchAgent on macOS)
  instead of a ``.lnk`` written through COM;
* ``pythonw.exe`` does not exist, so the child is started with
  ``start_new_session=True`` and its stdio detached — the terminal can close
  without taking Ultron with it;
* with no display there is no desktop app to start, so it says so and points at
  ``ultron-unix server run`` instead of failing obscurely.

Exit code 0: Ultron is running. 1: it isn't (the console keeps the reason).
"""

from __future__ import annotations

import argparse
import os
import re
import select
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from ultron_unix import capabilities, detect, paths, shell
from ultron_unix.errors import PlatformError

ROOT = Path(__file__).resolve().parents[2]
START_TIMEOUT_S = 240  # first start loads the server, the HUD and the voice models
EARS_GRACE_S = 45  # after the server is up, how long to wait for the microphone
LOG_NAME = "desktop.log"

SHORTCUT_NAME = "Ultron"
DESKTOP_FILE = "ultron.desktop"
SHORTCUT_DESCRIPTION = "Start Ultron: the tray icon, the floating orb and the Ultron window"

_PROGRESS = {
    "Starting OmniRoute": "Starting OmniRoute (model router)...",
    "Starting Ultron server": "Starting the Ultron server...",
    "Starting Ultron HUD": "Starting the Ultron window...",
    "Ears ready": "Microphone ready.",
}
_LINE = re.compile(r"^\S+ \S+ (?P<level>[A-Z]+) (?P<name>[\w.]+): (?P<msg>.*)$")
_PORTS = re.compile(r"Ultron uses API (\d+), HUD (\d+)")
_FAILED = ("Ultron isn't running", "keeps crashing", "Ultron desktop crashed")
INSTALL_HINT = "pip install './port[server]'"


@dataclass(frozen=True)
class Check:
    """One line of the launcher's report."""

    ok: bool
    text: str
    fix: str = ""


def say(text: str = "") -> None:
    print(text, flush=True)


def _first_run():
    """Upstream's setup module (cross-platform), imported lazily."""
    from ultron import first_run

    return first_run


def _setup_hint() -> str:
    return "start-ultron --setup"


# -- checks -----------------------------------------------------------------


def check_ai(keys: dict[str, str]) -> list[Check]:
    """Is there an AI to answer with?"""
    first_run = _first_run()
    provider = keys.get("ULTRON_PROVIDER", "").strip().lower()
    table = first_run.providers()
    setup = f"run: {_setup_hint()}"
    if provider:
        if provider not in table:
            return [Check(False, f"Unknown ULTRON_PROVIDER '{provider}'", setup)]
        _label, key_name, _base = table[provider]
        found = [Check(True, f"AI: {provider}")]
        if not keys.get(key_name):
            found.append(Check(False, f"{key_name} is empty: cloud answers will fail", setup))
        if provider == "custom" and not keys.get("ULTRON_API_BASE"):
            found.append(Check(False, "ULTRON_API_BASE is empty for 'custom'", setup))
        return found
    if first_run.omniroute_installed():
        return [Check(True, "AI: OmniRoute (model router)")]
    return [
        Check(False, "No cloud AI set up, and OmniRoute isn't installed: local model only", setup)
    ]


def check_local(keys: dict[str, str]) -> list[Check]:
    """The Ollama the app will use, and its two models (chat and screen reading)."""
    first_run = _first_run()
    setup = f"run: {_setup_hint()}"
    saved = keys.get("OLLAMA_HOST", "")
    url = first_run.ollama_url(saved or None)
    models = first_run.ollama_models(url)
    if models is None:
        return [
            Check(
                False,
                f"No Ollama at {url}: no local answers, no screen reading",
                "start Ollama (https://ollama.com/download), or set its address: " + setup,
            )
        ]
    found = [Check(True, f"Ollama at {url}")]
    chat = keys.get("OMNIROUTE_LOCAL_FALLBACK") or first_run.DEFAULT_LOCAL_MODEL
    vision = keys.get("ULTRON_VISION_MODEL") or first_run.DEFAULT_LOCAL_MODEL
    for what, model in (("Local model", chat), ("Screen-reading model", vision)):
        if what != "Local model" and model == chat:
            continue  # one model does both: checked once
        if first_run.has_model(models, model):
            found.append(Check(True, f"{what}: {model}"))
        else:
            found.append(
                Check(
                    False,
                    f"{what} {model} isn't in this Ollama",
                    f"{setup} to pick or download one, or: ollama pull {model}",
                )
            )
    return found


def check_install() -> list[Check]:
    """Can this checkout start the desktop app at all?"""
    found: list[Check] = []
    dist = ROOT / "frontend" / "dist"
    static = ROOT / "src" / "ultron" / "server" / "static"
    built = dist.is_dir() or static.is_dir()
    found.append(
        Check(
            built,
            "Web UI built" if built else "Web UI not built: the window will be empty",
            "cd frontend && npm ci && npm run build",
        )
    )
    found.append(
        Check(detect.has_display(), f"Display: {detect.session()}", "log in to a desktop session")
    )
    for label, module in (("fastapi", "fastapi"), ("uvicorn", "uvicorn")):
        found.append(Check(_module(module), f"{label} installed", INSTALL_HINT))
    tray = _module("pystray") and _module("PIL")
    found.append(
        Check(
            tray or detect.is_macos(),
            "Tray icon available" if tray else "pystray not installed: no tray icon",
            "pip install 'ultron-unix[tray]'",
        )
    )
    return found


def _module(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def report(checks: list[Check]) -> None:
    """One line per check; failures carry their fix."""
    for check in checks:
        say(f"  [{'OK' if check.ok else '!'}] {check.text}")
        if not check.ok and check.fix:
            say(f"      {check.fix}")
    bad = sum(1 for check in checks if not check.ok)
    say("")
    say(f"{len(checks) - bad} ok, {bad} to look at (none of them stop Ultron).")


# -- running copies ---------------------------------------------------------


def desktop_processes() -> list:
    """Running Ultron desktop apps, excluding this launcher."""
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is a hard dependency
        return []
    found = []
    for process in psutil.process_iter():
        try:
            cmdline = " ".join(process.cmdline() or [])
            pid = process.pid
        except (psutil.Error, OSError):
            continue
        if "ultron.ultron_desktop" in cmdline and pid != os.getpid():
            found.append(process)
    return found


def listening_ports(ports: list[int], wait_s: float = 0.25) -> list[int]:
    """Which of these local ports something listens on (all asked at once)."""
    pending: dict[socket.socket, int] = {}
    found: list[int] = []
    try:
        for port in ports:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setblocking(False)
            pending[sock] = port
            sock.connect_ex(("127.0.0.1", port))
        deadline = time.monotonic() + wait_s
        while pending and (left := deadline - time.monotonic()) > 0:
            _readable, writable, failed = select.select([], list(pending), list(pending), left)
            for sock in set(writable) | set(failed):
                port_number = pending.pop(sock, None)
                if port_number is None:
                    continue
                if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                    found.append(port_number)
                sock.close()
    finally:
        for sock in pending:
            sock.close()
    return sorted(found)


def server_up(port: int = 8000, *, timeout: float = 2.0) -> bool:
    """Whether Ultron's API answers on this port or the next few it may have taken."""
    try:
        import httpx
    except ImportError:  # pragma: no cover - httpx ships with the server extra
        return bool(listening_ports([port]))
    for candidate in listening_ports(list(range(port, port + 10))):
        try:
            response = httpx.get(
                f"http://127.0.0.1:{candidate}/v1/speech/health", timeout=timeout
            )
            if "available" in response.json():
                return True
        except Exception:  # noqa: BLE001 - any failure means "not up yet"
            continue
    return False


def wait_for_start(procs: list) -> bool:
    """Wait for a copy that is still starting; never stop a start that is going well."""
    try:
        import psutil
    except ImportError:  # pragma: no cover
        return False
    try:
        started = min(process.create_time() for process in procs)
    except (psutil.Error, ValueError):
        return False
    if time.time() - started < START_TIMEOUT_S:
        say("An Ultron copy is still starting: waiting for it...")
        for _ in range(int(START_TIMEOUT_S)):
            if server_up():
                return True
            if not any(process.is_running() for process in procs):
                return False
            time.sleep(1)
    return False


def stop(procs: list) -> None:
    """Ask a stuck copy to quit, then insist."""
    for process in procs:
        try:
            process.terminate()
        except Exception:  # noqa: BLE001 - already gone
            continue
    deadline = time.time() + 10
    while time.time() < deadline:
        if not desktop_processes():
            return
        time.sleep(0.5)
    for process in procs:
        try:
            process.kill()
        except Exception:  # noqa: BLE001
            continue


# -- starting ---------------------------------------------------------------


def start_app(*, detach: bool = True) -> subprocess.Popen:
    """Start the desktop app detached, the way pythonw + DETACHED_PROCESS did."""
    command = [sys.executable, "-m", "ultron.ultron_desktop", "--open"]
    return subprocess.Popen(
        command,
        cwd=str(ROOT),
        start_new_session=detach,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "ULTRON_UNIX_LAUNCHED": "1"},
    )


def new_lines(log: Path, offset: int) -> tuple[list[str], int]:
    """Whole new lines since *offset* (a half-written line waits for next time)."""
    try:
        with log.open("rb") as handle:
            handle.seek(offset)
            data = handle.read()
    except OSError:
        return [], offset
    end = data.rfind(b"\n") + 1
    text = data[:end].decode("utf-8", "replace")
    return text.splitlines(), offset + end


def follow(proc: subprocess.Popen, log: Path, offset: int) -> bool:
    """Show the app's progress until it is up (True) or has failed (False)."""
    port, up_at, start, ears = 8000, 0.0, time.time(), False
    while True:
        lines, offset = new_lines(log, offset)
        for line in lines:
            match = _LINE.match(line)
            if not match:
                continue
            level, message = match["level"], match["msg"]
            if ports := _PORTS.search(message):
                port = int(ports[1])
                say(f"  Ports taken by another app: using {port} and {ports[2]}")
            elif message in _PROGRESS:
                say(f"  {_PROGRESS[message]}")
            elif level in ("WARNING", "ERROR", "CRITICAL"):
                say(f"  [{'!' if level == 'WARNING' else 'X'}] {message}")
            ears = ears or message == "Ears ready"
            if level in ("ERROR", "CRITICAL") and message.startswith(_FAILED):
                return False
        if proc.poll() is not None:
            say(f"  [X] Ultron stopped (exit code {proc.returncode}).")
            return False
        now = time.time()
        if not up_at and server_up(port):
            up_at = now
            say("  The Ultron server is up.")
        if up_at and ears:
            return True
        if up_at and now - up_at > EARS_GRACE_S:
            say("  [!] The microphone is still loading; Ultron is running anyway.")
            return True
        if now - start > START_TIMEOUT_S:
            say(f"  [X] Ultron didn't come up within {START_TIMEOUT_S // 60} minutes.")
            return False
        time.sleep(0.5)


def show_log_tail(log: Path, offset: int) -> None:
    lines, _ = new_lines(log, offset)
    if lines:
        say("")
        say(f"Last lines of {log}:")
        for line in lines[-15:]:
            say(f"  {line}")


def desktop_log() -> Path:
    return paths.config_dir() / LOG_NAME


# -- shortcuts (Windows .lnk -> .desktop / LaunchAgent) ---------------------


def shortcut_paths() -> list[Path]:
    """Where the launcher entry goes: the app menu, the desktop, autostart."""
    home = Path.home()
    if detect.is_macos():
        return [home / "Applications" / "Ultron.app"]
    applications = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    candidates = [
        applications / "applications" / DESKTOP_FILE,
        Path(os.environ.get("XDG_DESKTOP_DIR", home / "Desktop")),
    ]
    return candidates


def desktop_entry_text() -> str:
    """The freedesktop launcher, pointing at this interpreter and this checkout."""
    target = f"{sys.executable} -m ultron_unix.launcher"
    return "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Version=1.0",
            f"Name={SHORTCUT_NAME}",
            f"Comment={SHORTCUT_DESCRIPTION}",
            f"Exec={target}",
            f"Path={ROOT}",
            "Icon=utilities-terminal",
            "Terminal=true",
            "Categories=Utility;",
            "Keywords=assistant;ai;ultron;",
            "StartupNotify=false",
            "",
        ]
    )


def install_shortcuts() -> list[Path]:
    """Write the launcher entry into the app menu and on the Desktop."""
    made: list[Path] = []
    body = desktop_entry_text()
    for target in shortcut_paths():
        if detect.is_macos():
            continue  # osascript/automator territory; `install.sh` writes the .app
        if target.name == "Desktop" and not target.is_dir():
            continue
        destination = target / DESKTOP_FILE if target.is_dir() else target
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(body, encoding="utf-8")
        destination.chmod(0o755)
        if shell.which("update-desktop-database"):
            shell.run(["update-desktop-database", str(destination.parent)])
        made.append(destination)
    return made


# -- main -------------------------------------------------------------------


def headless_hint() -> str:
    return (
        "There is no display here, so the tray icon, the orb and the window cannot\n"
        "open. For a headless box run the server instead:\n"
        "  ultron-unix server init && ultron-unix server check && ultron-unix server run"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="start-ultron")
    parser.add_argument("--setup", action="store_true", help="ask the setup questions again")
    parser.add_argument("--no-start", action="store_true", help="setup and checks only")
    parser.add_argument(
        "--shortcut",
        action="store_true",
        help="add Ultron to the app menu and the Desktop, then exit",
    )
    args = parser.parse_args(argv)

    say("Ultron")
    say("------")
    if args.shortcut:
        return create_shortcuts()

    first_run = _first_run()
    interactive = sys.stdin is not None and sys.stdin.isatty()
    try:
        first_run.ensure(force=args.setup, interactive=interactive, say=say)
    except (OSError, PlatformError) as exc:
        say(f"[X] Couldn't write the settings file: {exc}")
        return 1

    keys = first_run.read_keys()
    say("")
    say("Checking...")
    checks = check_ai(keys) + check_local(keys) + check_install()
    report(checks)
    if args.no_start:
        return 0

    if not detect.has_display():
        say("")
        say(f"[X] {headless_hint()}")
        return 1

    say("")
    running = desktop_processes()
    if running and (server_up() or wait_for_start(running)):
        say("Ultron is already running: opening its window.")
        start_app()  # a second copy only brings the window to the front
        return 0
    running = desktop_processes()  # one that was starting may have exited meanwhile
    if running:
        say("[!] An Ultron copy is running but isn't working (no server).")
        say("    It has to stop before Ultron can start again.")
        if not interactive or not _confirm("Stop it now?"):
            say("    Quit it from the tray icon (right-click > Quit), then start again.")
            return 1
        stop(running)
        if desktop_processes():
            say("[X] It didn't stop. End its process yourself, then start again.")
            return 1
        say("  Stopped.")

    log = desktop_log()
    offset = log.stat().st_size if log.exists() else 0
    say("Starting Ultron (the first start can take a minute)...")
    try:
        proc = start_app()
    except OSError as exc:
        say(f"[X] Couldn't start Ultron: {exc}")
        return 1
    if not follow(proc, log, offset):
        show_log_tail(log, offset)
        say("")
        say("Ultron didn't start. The lines above say why; desktop.log and")
        say(f"desktop-services.log in {paths.config_dir()} have the details.")
        return 1
    say("")
    say('[OK] Ultron is running. Say "Ultron", or click the orb.')
    say("     The tray icon has Quit and other options.")
    return 0


def _confirm(question: str, default: bool = False) -> bool:
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        answer = input(f"{question} {suffix} ").strip().lower()
    except EOFError:
        return default
    if not answer:
        return default
    return answer.startswith("y")


def create_shortcuts() -> int:
    """The --shortcut action: say where each entry went, or why none did."""
    if detect.is_macos():
        say("[!] On macOS the app bundle is written by port/install/install.sh")
        return 1
    try:
        made = install_shortcuts()
    except OSError as exc:
        say(f"[X] Couldn't create the shortcuts: {exc}")
        return 1
    if not made:
        say("[!] No application-menu directory to put the entry in.")
        return 1
    for path in made:
        say(f"  [OK] {path}")
    say("")
    say('Open Ultron from your app menu, or say "Ultron" once it is running.')
    return 0


def summary() -> dict[str, object]:
    """Machine-readable state, for `doctor --json` and tests."""
    return {
        "display": detect.has_display(),
        "session": detect.session(),
        "root": str(ROOT),
        "log": str(desktop_log()),
        "capabilities": capabilities.matrix(),
        "shortcut": [str(path) for path in shortcut_paths()],
    }


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
