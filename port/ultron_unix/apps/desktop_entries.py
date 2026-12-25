"""A real freedesktop ``.desktop`` reader: the Linux equivalent of the Start Menu.

Windows builds indexed ``%ProgramData%\\...\\Start Menu\\*.lnk``. Linux installs
the same information as ``.desktop`` files, so this module implements the parts
of the Desktop Entry spec Ultron needs: localised names, hidden/no-display
flags, Desktop Actions and ``Exec`` field codes.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from ultron_unix import paths

_ESCAPES = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}
_FIELD_CODE = re.compile(r"%[fFuUidDnNickvm]")


def unescape(value: str) -> str:
    """Resolve the spec's backslash escapes in a string value."""
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value):
            following = value[index + 1]
            if following in _ESCAPES:
                out.append(_ESCAPES[following])
                index += 2
                continue
            out.append(following)
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def split_exec(command: str) -> list[str]:
    """Split an ``Exec`` value into argv, honouring quotes, dropping field codes."""
    try:
        parts = shlex.split(command, posix=True)
    except ValueError:
        parts = command.split()
    cleaned: list[str] = []
    for part in parts:
        stripped = _FIELD_CODE.sub("", part).strip()
        if stripped:
            cleaned.append(stripped)
    return cleaned


@dataclass(frozen=True)
class Action:
    """A Desktop Action (a right-click menu entry)."""

    name: str
    exec_line: str

    def command(self) -> list[str]:
        return split_exec(self.exec_line)


@dataclass(frozen=True)
class Entry:
    """One ``.desktop`` file, as far as Ultron cares."""

    path: Path
    desktop_id: str
    name: str
    exec_line: str = ""
    generic_name: str = ""
    comment: str = ""
    icon: str = ""
    try_exec: str = ""
    terminal: bool = False
    hidden: bool = False
    no_display: bool = False
    only_show_in: tuple[str, ...] = ()
    not_show_in: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    startup_wm_class: str = ""
    actions: tuple[Action, ...] = field(default_factory=tuple)

    def command(self) -> list[str]:
        return split_exec(self.exec_line)

    def visible(self, desktop: str | None) -> bool:
        """Respect Hidden, NoDisplay, OnlyShowIn and NotShowIn."""
        if self.hidden or self.no_display or not self.exec_line:
            return False
        current = (desktop or "").upper()
        if (
            self.only_show_in
            and current
            and current not in {item.upper() for item in self.only_show_in}
        ):
            return False
        if current and current in {item.upper() for item in self.not_show_in}:
            return False
        return True

    def alias_names(self) -> set[str]:
        """Every name a user might say for this app."""
        names = {self.name, self.generic_name, self.desktop_id, Path(self.desktop_id).stem}
        names.update(self.keywords)
        return {name.strip().lower() for name in names if name and name.strip()}


def locale_keys(base: str = "Name") -> list[str]:
    """Locales to try, most specific first: Name[hi_IN], Name[hi]."""
    raw = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    locale = raw.split(".")[0].strip()
    if not locale:
        return []
    keys: list[str] = []
    if "@" in locale:
        language, _, modifier = locale.partition("@")
        keys.append(f"{base}[{language}@{modifier}]")
        locale = language
    keys.append(f"{base}[{locale}]")
    short = locale.split("_")[0]
    if short != locale:
        keys.append(f"{base}[{short}]")
    return keys


def localised(values: dict[str, str], base: str = "Name") -> str:
    """The value for the current locale, else the plain key."""
    for key in locale_keys(base):
        if key in values:
            return values[key]
    return values.get(base, "")


def parse(text: str, path: Path, desktop_id: str = "") -> Entry | None:
    """Parse one ``.desktop`` file's text."""
    group = ""
    values: dict[str, str] = {}
    action_values: dict[str, dict[str, str]] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1]
            if group.startswith("Desktop Action "):
                action_values.setdefault(group[len("Desktop Action ") :], {})
            continue
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key, value = key.strip(), value.strip()
        if group == "Desktop Entry":
            values[key] = value
        elif group.startswith("Desktop Action ") and key in {"Name", "Exec"}:
            action_values[group[len("Desktop Action ") :]][key] = value

    if values.get("Type", "Application") != "Application":
        return None
    name = localised(values) or Path(desktop_id or path.name).stem
    if not values.get("Exec"):
        return None
    return Entry(
        path=path,
        desktop_id=desktop_id or path.name,
        name=unescape(name),
        exec_line=unescape(values.get("Exec", "")),
        generic_name=unescape(localised(values, "GenericName")),
        comment=unescape(values.get("Comment", "")),
        icon=values.get("Icon", ""),
        try_exec=values.get("TryExec", ""),
        terminal=values.get("Terminal", "false").strip().lower() == "true",
        hidden=values.get("Hidden", "false").strip().lower() == "true",
        no_display=values.get("NoDisplay", "false").strip().lower() == "true",
        only_show_in=tuple(filter(None, (values.get("OnlyShowIn", "").split(";")))),
        not_show_in=tuple(filter(None, (values.get("NotShowIn", "").split(";")))),
        categories=tuple(filter(None, values.get("Categories", "").split(";"))),
        keywords=tuple(
            unescape(item) for item in filter(None, values.get("Keywords", "").split(";"))
        ),
        startup_wm_class=values.get("StartupWMClass", ""),
        actions=tuple(
            Action(name=unescape(spec.get("Name", key)), exec_line=unescape(spec.get("Exec", "")))
            for key, spec in action_values.items()
            if spec.get("Exec")
        ),
    )


def parse_file(path: Path, desktop_id: str = "") -> Entry | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return parse(text, path, desktop_id)


def scan(dirs: list[Path] | None = None) -> dict[str, Entry]:
    """All visible entries keyed by desktop id, earlier directories winning."""
    found: dict[str, Entry] = {}
    # Flatpak and Snap install nested app ids (org.x.App / snap.name_app.desktop):
    # the id is the path relative to the applications dir, with / -> -.
    for directory in dirs or paths.applications_dirs():
        if not directory.is_dir():
            continue
        for probe in sorted(directory.rglob("*.desktop")):
            try:
                relative = probe.relative_to(directory)
            except ValueError:
                continue
            desktop_id = "-".join(relative.parts).removesuffix(".desktop") + ".desktop"
            if desktop_id in found:
                continue
            entry = parse_file(probe, desktop_id)
            if entry is not None:
                found[desktop_id] = entry
    return found
