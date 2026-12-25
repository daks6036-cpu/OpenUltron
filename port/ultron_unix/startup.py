"""Startup apps: XDG autostart, systemd user units, and macOS LaunchAgents.

Upstream read and wrote ``HKCU\\...\\Run`` and the StartupApproved key through
``winreg``. Both desktops here keep the same idea in files, so this module
reads and edits those files (and calls ``systemctl --user`` for units).
"""

from __future__ import annotations

import os
import plistlib
import re
from dataclasses import dataclass
from pathlib import Path

from ultron_unix import detect, paths, shell

XDG = "xdg"
SYSTEMD = "systemd"
LAUNCHD = "launchd"

USER = "user"
SYSTEM = "system"


@dataclass(frozen=True)
class StartupEntry:
    """One thing that starts with the session."""

    name: str
    enabled: bool
    scope: str
    kind: str
    path: Path
    command: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "enabled": self.enabled,
            "scope": self.scope,
            "kind": self.kind,
            "path": str(self.path),
            "command": self.command,
        }


def _xdg_value(text: str, key: str) -> str:
    match = re.search(rf"^{re.escape(key)}\s*=\s*(.*)$", text, re.MULTILINE)
    return match.group(1).strip() if match else ""


def _set_xdg_value(text: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}\s*=.*$", re.MULTILINE)
    if pattern.search(text):
        return pattern.sub(f"{key}={value}", text, count=1)
    if not text.endswith("\n"):
        text += "\n"
    return f"{text}{key}={value}\n"


def xdg_entries() -> list[StartupEntry]:
    """Autostart ``.desktop`` files, user first (user overrides system)."""
    entries: dict[str, StartupEntry] = {}
    for directory, scope in [(d, SYSTEM) for d in reversed(paths.system_autostart_dirs())] + [
        (paths.autostart_dir(), USER)
    ]:
        if not directory.is_dir():
            continue
        for probe in sorted(directory.glob("*.desktop")):
            try:
                text = probe.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            name = _xdg_value(text, "Name") or probe.stem
            hidden = _xdg_value(text, "Hidden").lower() == "true"
            entries[name] = StartupEntry(
                name=name,
                enabled=not hidden,
                scope=scope,
                kind=XDG,
                path=probe,
                command=_xdg_value(text, "Exec"),
            )
    return list(entries.values())


def systemd_entries() -> list[StartupEntry]:
    """Units in ``~/.config/systemd/user`` that can run at login."""
    directory = paths.systemd_user_dir()
    if not directory.is_dir():
        return []
    entries: list[StartupEntry] = []
    for probe in sorted(directory.glob("*.service")):
        enabled = False
        if shell.has("systemctl"):
            result = shell.run(["systemctl", "--user", "is-enabled", probe.stem], timeout=5)
            enabled = result.out.strip() in {"enabled", "enabled-runtime"}
        entries.append(
            StartupEntry(
                name=probe.stem,
                enabled=enabled,
                scope=USER,
                kind=SYSTEMD,
                path=probe,
                command=_xdg_value(probe.read_text(errors="replace"), "ExecStart"),
            )
        )
    return entries


def launchd_entries() -> list[StartupEntry]:
    """``LaunchAgent`` plists (user and system)."""
    entries: list[StartupEntry] = []
    for directory, scope in (
        (paths.launch_agents_system_dir(), SYSTEM),
        (paths.launch_agents_dir(), USER),
    ):
        if not directory.is_dir():
            continue
        for probe in sorted(directory.glob("*.plist")):
            try:
                with probe.open("rb") as handle:  # noqa: PTH123
                    data = plistlib.load(handle)
            except (OSError, plistlib.InvalidFileException, ValueError):
                continue
            label = str(data.get("Label") or probe.stem)
            argv = data.get("ProgramArguments") or [data.get("Program", "")]
            entries.append(
                StartupEntry(
                    name=label,
                    # LaunchAgents are enabled unless Disabled is set.
                    enabled=not bool(data.get("Disabled", False)),
                    scope=scope,
                    kind=LAUNCHD,
                    path=probe,
                    command=" ".join(str(part) for part in argv if part),
                )
            )
    return entries


def entries() -> list[StartupEntry]:
    """Everything that starts with the session, on this OS."""
    if detect.is_macos():
        return launchd_entries()
    return systemd_entries() + xdg_entries()


def find(name: str) -> StartupEntry | None:
    needle = name.strip().lower()
    if not needle:
        return None
    for entry in entries():
        if needle == entry.name.lower() or needle in entry.name.lower():
            return entry
    return None


def _xdg_user_override(entry: StartupEntry, hidden: bool) -> Path:
    """Write the enable/disable flag where the user owns it.

    Disabling a system-wide autostart entry cannot touch ``/etc``, so the spec's
    answer is a same-named file in the user directory with Hidden=true.
    """
    if entry.scope == USER and entry.path.parent == paths.autostart_dir():
        target = entry.path
    else:
        target = paths.autostart_dir() / entry.path.name
    text = (
        target.read_text(encoding="utf-8", errors="replace")
        if target.exists()
        else entry.path.read_text(encoding="utf-8", errors="replace")
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        _set_xdg_value(text, "Hidden", "true" if hidden else "false"), encoding="utf-8"
    )
    return target


def _systemd(entry: StartupEntry, enabled: bool) -> bool:
    if not shell.has("systemctl"):
        return False
    verb = "enable" if enabled else "disable"
    return shell.run(["systemctl", "--user", verb, entry.path.stem], timeout=15).ok


def _launchd(entry: StartupEntry, enabled: bool) -> bool:
    if entry.scope != USER:
        return False
    try:
        with entry.path.open("rb") as handle:
            data = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False
    if enabled:
        data.pop("Disabled", None)
    else:
        data["Disabled"] = True
    with entry.path.open("wb") as handle:  # noqa: PTH123
        plistlib.dump(data, handle)
    if shell.has("launchctl"):
        domain = f"gui/{os.getuid()}"
        shell.run(["launchctl", "bootout", f"{domain}/{entry.name}"], timeout=10)
        if enabled:
            shell.run(["launchctl", "bootstrap", domain, str(entry.path)], timeout=10)
    return True


def set_enabled(name: str, enabled: bool) -> tuple[bool, str]:
    """Enable/disable a startup entry. Returns (changed, message)."""
    entry = find(name)
    if entry is None:
        return False, f"No startup app matches {name}."
    if entry.kind == SYSTEMD:
        ok = _systemd(entry, enabled)
    elif entry.kind == LAUNCHD:
        ok = _launchd(entry, enabled)
    else:
        if entry.scope == SYSTEM:
            _xdg_user_override(entry, hidden=not enabled)  # a per-user override, not /etc
            ok = True
        else:
            _xdg_user_override(entry, hidden=not enabled)
            ok = True
    if not ok:
        return (
            False,
            f"I couldn't change {entry.name}: the desktop's own settings tool "
            "is the reliable way here.",
        )
    state = "now" if enabled else "no longer"
    return True, f"{entry.name} will {state} start with your session."


def disable_command(kind: str) -> str:
    """The command a doctor message points the user at."""
    return {
        SYSTEMD: "systemctl --user disable <unit>",
        LAUNCHD: "launchctl bootout gui/$UID/<label>",
        XDG: "GNOME Tweaks > Startup Applications, or delete the .desktop file",
    }.get(kind, "")
