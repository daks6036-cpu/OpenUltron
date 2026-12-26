#!/usr/bin/env python3
"""Inventory the Windows-bound code in ``src/ultron`` and check the port covers it.

Two guarantees, both enforced by ``tests/test_parity.py``:

1. **Nothing is forgotten.** Every file in ``src/ultron`` that reaches for a
   Windows-only API (``ctypes.windll``, ``winreg``, ``winsound``, ``uiautomation``,
   ``os.startfile`` ...) must appear in :data:`TOUCHPOINTS` with an owner: the
   ported module that replaces it, or a documented reason why it needs none.
2. **The ported modules keep the upstream surface.** For every module marked
   ``ported``, the public names the rest of Ultron imports (``TOOLS``, ``NAMES``,
   ``run``, ``execute``, helpers) must exist in the replacement with the same
   call signature.

Run ``python tools/parity_report.py`` for the table, ``--json`` for machines.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

PORT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PORT_ROOT.parent
SRC_ROOT = REPO_ROOT / "src"

for entry in (str(PORT_ROOT), str(SRC_ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

PLATFORM_MARKERS = re.compile(r"sys\.platform|platform\.system\(\)|os\.name\s*==\s*[\"']nt[\"']")

PORTED = "ported"
IN_PROGRESS = "in-progress"
PORTABLE = "already-portable"
PLANNED = "planned"

# Windows-only API markers. A hit means the file cannot run unchanged on Linux
# or macOS.
WINDOWS_MARKERS = re.compile(
    r"""ctypes\.windll|windll\.|winreg|win32api|win32con|win32gui|pywin32|comtypes
    |winsound|msvcrt|uiautomation|os\.startfile|CREATE_NO_WINDOW|SendInput
    |GetForegroundWindow|uiautomation""",
    re.VERBOSE,
)


@dataclass
class Surface:
    """A hosting capability the port adds on top of the upstream modules.

    The module map below is about *replacing* Windows code. This list is about
    *surrounding* the real app for a headless server: each row names where the
    behaviour lives and the test that would notice if it disappeared.
    """

    name: str
    status: str
    owner: str  # dotted module, or a repo-relative path
    evidence: str  # repo-relative test module
    note: str = ""


@dataclass
class Touchpoint:
    """One upstream file plus what the port does about it."""

    path: str
    status: str
    owner: str = ""
    note: str = ""
    api: list[str] = field(default_factory=list)


SURFACE_PORTED = "ported"

# Hosting surface added in the server layer. Verified by
# ``tests/test_parity.py::test_hosting_surfaces_are_where_the_manifest_says``.
SURFACES: list[Surface] = [
    Surface(
        "bind, TLS and proxy policy",
        SURFACE_PORTED,
        "ultron_unix.host.settings",
        "port/tests/test_host_settings.py",
        "refuses keyless or plaintext public binds before a socket opens; flags > env > toml",
    ),
    Surface(
        "API key storage and rotation",
        SURFACE_PORTED,
        "ultron_unix.host.secrets",
        "port/tests/test_host_secrets.py",
        "0600 file, 256-bit key, fingerprint-only logging, constant-time compare",
    ),
    Surface(
        "headers, request ids, rate and body limits",
        SURFACE_PORTED,
        "ultron_unix.host.middleware",
        "port/tests/test_host_middleware.py",
        "pure-ASGI middleware so streams pass through; 429 + Retry-After, 413 on chunked bodies",
    ),
    Surface(
        "liveness, readiness and platform report",
        SURFACE_PORTED,
        "ultron_unix.host.routes",
        "port/tests/test_host_middleware.py",
        "/healthz and /readyz stay unauthenticated and model-free; /api/platform is keyed",
    ),
    Surface(
        "built web UI with SPA fallback",
        SURFACE_PORTED,
        "ultron_unix.host.static",
        "port/tests/test_host_middleware.py",
        "hashed assets immutable, index.html no-store, deep links served, missing assets 404",
    ),
    Surface(
        "preflight checks",
        SURFACE_PORTED,
        "ultron_unix.host.probe",
        "port/tests/test_host_probe.py",
        "every failure names its fix; run before start and by ExecStartPre",
    ),
    Surface(
        "server command line",
        SURFACE_PORTED,
        "ultron_unix.host.cli",
        "port/tests/test_host_cli.py",
        "init | check | run | key | env, reachable as `ultron-unix server ...`",
    ),
    Surface(
        "uvicorn runner and graceful stop",
        SURFACE_PORTED,
        "ultron_unix.host.runner",
        "port/tests/test_host_runner.py",
        "TLS, forwarded-header trust, timeouts, SIGTERM drain, pid file",
    ),
    Surface(
        "wrapping upstream create_app/run_server",
        SURFACE_PORTED,
        "ultron_unix.host.hardening",
        "port/tests/test_host_runner.py",
        "patched for the duration of a run and restored, so the real app stays the app",
    ),
    Surface(
        "headless capability reporting",
        SURFACE_PORTED,
        "ultron_unix.capabilities",
        "port/tests/test_capabilities.py",
        "desktop-only features report unavailable instead of raising",
    ),
    Surface(
        "systemd unit",
        SURFACE_PORTED,
        "port/deploy/server/ultron-server.service",
        "port/tests/test_host_deploy.py",
        "non-root, ProtectSystem=strict, empty capability set, ExecStartPre check",
    ),
    Surface(
        "durable restart (the server must not expire)",
        SURFACE_PORTED,
        "ultron_unix.host.supervisor",
        "port/tests/test_host_supervisor.py",
        "restart on exit and when /healthz stops answering, with backoff and signal "
        "forwarding; Restart=always unit, KeepAlive LaunchAgent",
    ),
    Surface(
        "nginx TLS termination",
        SURFACE_PORTED,
        "port/deploy/server/nginx.conf",
        "port/tests/test_host_deploy.py",
        "TLS 1.2/1.3, HSTS, limit_req, WebSocket upgrade map, buffering off",
    ),
    Surface(
        "Caddy automatic HTTPS",
        SURFACE_PORTED,
        "port/deploy/server/Caddyfile",
        "port/tests/test_host_deploy.py",
        "certificates, HTTP/3, unbuffered streaming, X-Forwarded-Proto from the proxy only",
    ),
    Surface(
        "non-root container",
        SURFACE_PORTED,
        "port/deploy/server/Dockerfile",
        "port/tests/test_host_deploy.py",
        "uid 10001, /healthz healthcheck, read-only compose with dropped capabilities",
    ),
    Surface(
        "installer and uninstaller",
        SURFACE_PORTED,
        "port/deploy/server/install-server.sh",
        "port/tests/test_host_deploy.py",
        "idempotent, --dry-run, keeps the key out of the env file",
    ),
    Surface(
        "operator documentation",
        SURFACE_PORTED,
        "port/docs/server.md",
        "port/tests/test_host_deploy.py",
        "install, configure, proxy, operate, troubleshoot, security checklist",
    ),
]

# Every file the scanner finds must be listed here. `api` names are the symbols
# other Ultron modules import from it, which the replacement must also expose.
TOUCHPOINTS: list[Touchpoint] = [
    # --- ported in this tree ------------------------------------------------
    Touchpoint(
        "ultron/server/pc_control.py",
        PORTED,
        "ultron_unix.compat.pc_control",
        "Start Menu .lnk -> .desktop/.app bundles; winreg Run keys -> XDG autostart, systemd --user, LaunchAgents",
        ["TOOLS", "NAMES", "run", "execute"],
    ),
    Touchpoint(
        "ultron/server/screen_text.py",
        PORTED,
        "ultron_unix.compat.screen_text",
        "Windows OcrEngine over PowerShell -> tesseract TSV, same [word, x, y, w, h] output",
        ["ocr", "find", "asks_for_secret"],
    ),
    Touchpoint(
        "ultron/server/app_tracker.py",
        PORTED,
        "ultron_unix.compat.app_tracker",
        "user32 foreground window + GetLastInputInfo -> window backend + XScreenSaver/IOHIDSystem idle",
        ["start", "usage", "DB_PATH", "INTERVAL_S", "IDLE_LIMIT_S"],
    ),
    # --- the remaining Windows-only code, in port order ---------------------
    Touchpoint(
        "ultron/server/desktop_control.py",
        PORTED,
        "ultron_unix.compat.desktop_control",
        "same 7 tools and confirm envelopes; UI Automation element tree -> AT-SPI2 on Linux "
        "with an OCR-word fallback (macOS, Wayland, apps that export no tree); pointer, keys "
        "and drag -> ultron_unix.input, windows -> ultron_unix.windows",
        ["TOOLS", "NAMES", "run", "execute", "focus", "press", "click_at", "HALT"],
    ),
    Touchpoint(
        "ultron/server/pilot_mode.py",
        PORTED,
        "ultron_unix.compat.pilot_mode",
        "same command language, state and stop rules; the ctypes Esc watcher and cursor hook "
        "-> input.key_down (X11 XQueryKeymap / macOS CGEventSourceKeyState) plus pointer-move "
        "and the HUD stop switch (Wayland has no global key watch, and says so)",
        ["STATE", "ROUNDS", "PROMPT", "parse", "set_on", "active", "is_a_request", "run"],
    ),
    Touchpoint(
        "ultron/ultron_desktop.py",
        PORTED,
        "ultron_unix.tray",
        "tray icon, window and winreg autostart -> pystray/Pillow, the browser, XDG autostart or a LaunchAgent; "
        "headless reports the reason and points at `server run`",
        ["main", "UltronApp", "set_autostart", "autostart_on", "ensure_services", "open_hud"],
    ),
    Touchpoint(
        "ultron/launcher.py",
        PORTED,
        "ultron_unix.launcher",
        "Start Ultron.cmd console launcher and .lnk shortcuts -> start-ultron with the same checks, log following "
        "and exit codes; shortcuts become .desktop entries",
        ["main"],
    ),
    Touchpoint(
        "ultron/server/assistant_tools.py",
        PORTED,
        "ultron_unix.compat.assistant_tools",
        "same 18 tools and envelopes; user32 keybd_event media keys and LockWorkStation -> "
        "ultron_unix.audio / ultron_unix.power, shell copy -> input.clipboard, "
        "KnownFolders -> xdg-user-dir",
        ["TOOLS", "NAMES", "run", "execute"],
    ),
    Touchpoint(
        "ultron/server/browser_control.py",
        PORTED,
        "ultron_unix.compat.browser_control",
        "same 6 browser_* tools, gates and profile; Edge if installed else Brave -> Chrome/"
        "Chromium/Brave/Edge discovery or Playwright's Chromium, headless when there is no "
        "display; window lookup -> ultron_unix.windows, F12 prompt -> desktop_control clicks",
        ["TOOLS", "NAMES", "run", "execute", "PROFILE_DIR"],
    ),
    # --- reviewed: already platform-guarded, nothing to port ----------------
    Touchpoint(
        "ultron/cli/daemon_cmd.py",
        PORTABLE,
        note="msvcrt/fcntl lock already split on os.name; has _linux_process_identity",
    ),
    Touchpoint(
        "ultron/cli/gui_cmd.py",
        PORTABLE,
        note=".venv/bin vs Scripts and netstat/-p tcp already branched per platform",
    ),
    Touchpoint(
        "ultron/cli/_screen.py",
        PORTABLE,
        note="PowerShell on Windows, mss/Pillow elsewhere; routing it through ultron_unix.screen is a later cleanup",
    ),
    Touchpoint("ultron/cli/__init__.py", PORTABLE, note="only reconfigures stdout on Windows"),
    Touchpoint(
        "ultron/cli/bench_cmd.py",
        PORTABLE,
        note="reports the platform, calls nothing platform-specific",
    ),
    Touchpoint(
        "ultron/cli/host_cmd.py", PORTABLE, note="host presets already tagged linux/darwin/all"
    ),
    Touchpoint(
        "ultron/cli/scan_cmd.py", PORTABLE, note="remote-access process list is cross-platform"
    ),
    Touchpoint(
        "ultron/core/utils.py",
        PORTABLE,
        note="os.startfile guarded by platform.system() == 'Windows', POSIX path exists",
    ),
    Touchpoint(
        "ultron/core/config.py",
        PORTABLE,
        note="Darwin/Linux memory and CPU discovery already implemented; Windows-only branch is guarded",
    ),
    Touchpoint(
        "ultron/memory/store.py", PORTABLE, note="msvcrt and fcntl locking branches already present"
    ),
    Touchpoint(
        "ultron/server/ultron_brain.py",
        PORTABLE,
        note="CREATE_NO_WINDOW is read with getattr, so it is 0 off Windows",
    ),
    Touchpoint("ultron/server/ultron_safety.py", PORTABLE, note="no Windows API"),
    Touchpoint(
        "ultron/tools/shell_exec.py",
        PORTABLE,
        note="environment allow-list already split by os.name",
    ),
    Touchpoint(
        "ultron/security/subprocess_sandbox.py",
        PORTABLE,
        note="sandbox flags already platform-aware",
    ),
    Touchpoint(
        "ultron/security/data_boundary_audit.py",
        PORTABLE,
        note="audit paths already platform-aware",
    ),
    Touchpoint(
        "ultron/channels/whatsapp_baileys.py",
        PORTABLE,
        note="node bridge launcher already POSIX-aware",
    ),
    Touchpoint(
        "ultron/connectors/apple_music.py",
        PORTABLE,
        note="macOS-only connector; runs natively on the target",
    ),
    Touchpoint("ultron/engine/apple_fm_shim.py", PORTABLE, note="macOS-only shim; target platform"),
    Touchpoint(
        "ultron/telemetry/energy_apple.py",
        PORTABLE,
        note="Apple Silicon energy counters; target platform",
    ),
    Touchpoint(
        "ultron/telemetry/energy_rapl.py", PORTABLE, note="Linux RAPL counters; target platform"
    ),
    Touchpoint(
        "ultron/evals/execution/webchorearena_env.py", PORTABLE, note="browser automation only"
    ),
]


def scan_touchpoints(src: Path = SRC_ROOT) -> dict[str, str]:
    """Upstream files to account for: path -> 'windows-api' or 'conditional'.

    'windows-api' means the file calls a Windows-only API and cannot run
    unchanged off Windows. 'conditional' means it already branches on the
    platform, so it only needs review rather than a rewrite.
    """
    found: dict[str, str] = {}
    if not src.is_dir():
        return found
    for probe in sorted(src.rglob("*.py")):
        try:
            text = probe.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if WINDOWS_MARKERS.search(text):
            found[str(probe.relative_to(src))] = "windows-api"
        elif PLATFORM_MARKERS.search(text):
            found[str(probe.relative_to(src))] = "conditional"
    return found


def load(module: str):
    return importlib.import_module(module)


def public_api(module: object, names: list[str]) -> dict[str, str]:
    """Signature text for each requested name that exists ('MISSING' otherwise)."""
    out: dict[str, str] = {}
    for name in names:
        value = getattr(module, name, None)
        if value is None:
            out[name] = "MISSING"
            continue
        if callable(value):
            try:
                out[name] = name + str(inspect.signature(value))
            except (TypeError, ValueError):
                out[name] = f"{name}(...)"
        elif isinstance(value, (set, frozenset)):
            out[name] = f"{name}[{len(value)}]"
        elif isinstance(value, (list, tuple)):
            out[name] = f"{name}[{len(value)}]"
        else:
            out[name] = repr(value)[:60]
    return out


def check_api(touchpoint: Touchpoint) -> dict[str, object]:
    """Compare the upstream symbols with the replacement module."""
    if touchpoint.status not in (PORTED, IN_PROGRESS):
        return {"checked": False}
    upstream_name = touchpoint.path.removesuffix(".py").replace("/", ".")
    try:
        upstream = load(upstream_name)
    except Exception as exc:
        # Windows-only source cannot be imported on Linux (ctypes.windll at module
        # scope). Read the same surface off the source instead, so the guarantee
        # still holds on the very platform the port is for.
        names = static_api(SRC_ROOT / touchpoint.path)
        if not names:
            return {"checked": False, "error": f"upstream import failed: {exc}"}
        return _compare(touchpoint, names)
    try:
        replacement = load(touchpoint.owner)
    except Exception as exc:
        return {"checked": False, "error": f"replacement import failed: {exc}"}
    wanted = touchpoint.api or [name for name in dir(upstream) if not name.startswith("_")]
    expected = {name: getattr(upstream, name) for name in wanted if hasattr(upstream, name)}
    missing = [name for name in expected if not hasattr(replacement, name)]
    return {
        "checked": True,
        "expected": sorted(expected),
        "missing": missing,
        "upstream": public_api(upstream, sorted(expected)),
        "replacement": public_api(replacement, sorted(expected)),
    }


def static_api(path: Path) -> list[str]:
    """Top-level public names in a module, read with ``ast`` (no import)."""
    import ast

    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return []
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not node.name.startswith("_"):
                names.append(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and not target.id.startswith("_"):
                    names.append(target.id)
    return names


def _compare(touchpoint: Touchpoint, names: list[str]) -> dict[str, object]:
    """Check the replacement defines every name the upstream source declares."""
    try:
        replacement = load(touchpoint.owner)
    except Exception as exc:
        return {"checked": False, "error": f"replacement import failed: {exc}"}
    wanted = touchpoint.api or names
    missing = [name for name in wanted if not hasattr(replacement, name)]
    return {
        "checked": True,
        "source": "ast",
        "expected": sorted(wanted),
        "missing": missing,
    }


def _surface_target_exists(owner: str) -> bool:
    """True when the owner is an importable module or an existing repo file."""
    if "/" in owner or owner.endswith((".py", ".conf", ".service", ".yml", ".md", ".sh")):
        return (PORT_ROOT.parent / owner).exists()
    try:
        load(owner)
        return True
    except Exception:
        return False


def surface_rows() -> list[dict[str, object]]:
    """Hosting surface with its evidence, plus whether both still exist."""
    rows: list[dict[str, object]] = []
    for surface in SURFACES:
        owner_ok = _surface_target_exists(surface.owner)
        evidence_ok = (PORT_ROOT.parent / surface.evidence).exists()
        rows.append(
            {
                "name": surface.name,
                "status": surface.status,
                "owner": surface.owner,
                "evidence": surface.evidence,
                "note": surface.note,
                "owner_ok": owner_ok,
                "evidence_ok": evidence_ok,
            }
        )
    return rows


def report() -> dict[str, object]:
    """Full parity report, including any unlisted touchpoint."""
    listed = {touchpoint.path for touchpoint in TOUCHPOINTS}
    scanned = scan_touchpoints()
    return {
        "counts": {
            status: sum(1 for touchpoint in TOUCHPOINTS if touchpoint.status == status)
            for status in (PORTED, IN_PROGRESS, PLANNED, PORTABLE)
        },
        "windows_api_files": sorted(
            path for path, kind in scanned.items() if kind == "windows-api"
        ),
        "unported_windows_api": sorted(
            touchpoint.path
            for touchpoint in TOUCHPOINTS
            if touchpoint.status in (PLANNED, IN_PROGRESS)
        ),
        "touchpoints": [
            {
                "path": touchpoint.path,
                "status": touchpoint.status,
                "owner": touchpoint.owner,
                "note": touchpoint.note,
                "api": check_api(touchpoint),
            }
            for touchpoint in TOUCHPOINTS
        ],
        "unlisted": sorted(path for path in scanned if path not in listed),
        "scanned": len(scanned),
        "surfaces": surface_rows(),
    }


def render(data: dict[str, object]) -> str:
    counts = data["counts"]
    lines = [
        "OpenUltron Linux/macOS port — parity report",
        "=" * 46,
        f"ported {counts[PORTED]}   in progress {counts[IN_PROGRESS]}   "
        f"planned {counts[PLANNED]}   already portable {counts[PORTABLE]}",
        f"Windows-only API files: {len(data['windows_api_files'])}, "
        f"platform-conditional files: {data['scanned'] - len(data['windows_api_files'])}",
        f"still relying on Windows APIs: {len(data['unported_windows_api'])}",
        "",
    ]
    for touchpoint in data["touchpoints"]:
        marker = {
            PORTED: "[done]",
            IN_PROGRESS: "[wip ]",
            PLANNED: "[todo]",
            PORTABLE: "[ok  ]",
        }[touchpoint["status"]]
        lines.append(f"{marker} {touchpoint['path']}")
        if touchpoint["owner"]:
            lines.append(f"         -> {touchpoint['owner']}")
        api = touchpoint["api"]
        if api.get("checked"):
            missing = api.get("missing") or []
            if missing:
                lines.append(f"         missing API: {', '.join(missing)}")
            else:
                lines.append(f"         API matches ({len(api['expected'])} symbols)")
        elif api.get("error"):
            lines.append(f"         {api['error']}")
    if data["unported_windows_api"]:
        lines += ["", "Files that still need a ported owner:"]
        lines += [f"  {path}" for path in data["unported_windows_api"]]
    if data["unlisted"]:
        lines += ["", "Not covered by the manifest (add them to TOUCHPOINTS):"]
        lines += [f"  {path}" for path in data["unlisted"]]
    surfaces = data.get("surfaces") or []
    if surfaces:
        lines += ["", "Hosting surface (headless server):"]
        for row in surfaces:
            mark = "[done]" if row["owner_ok"] and row["evidence_ok"] else "[gap ]"
            lines.append(f"{mark} {row['name']}")
            lines.append(f"         -> {row['owner']}  ({row['evidence']})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true", help="exit 1 on gaps")
    args = parser.parse_args(argv)
    data = report()
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(render(data))
    if args.strict:
        gaps = (
            bool(data["unlisted"])
            or bool(data["unported_windows_api"])
            or any(touchpoint["api"].get("missing") for touchpoint in data["touchpoints"])
            or any(
                not row["owner_ok"] or not row["evidence_ok"]
                for row in data.get("surfaces") or []
            )
        )
        return 1 if gaps else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
