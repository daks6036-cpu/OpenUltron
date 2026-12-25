"""Launch apps, list what is installed, open paths and URLs."""

from __future__ import annotations

import re
import webbrowser
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ultron_unix import detect, paths, shell
from ultron_unix.errors import CommandMissing, PlatformError


@dataclass(frozen=True)
class App:
    """An installed application, whichever desktop it came from."""

    name: str
    path: Path
    kind: str  # "desktop" (XDG) or "bundle" (macOS .app)
    command: tuple[str, ...]
    terminal: bool = False
    generic_name: str = ""
    aliases: tuple[str, ...] = ()

    def launch(self) -> None:
        if not self.command:
            raise PlatformError(f"{self.name} has no launch command")
        shell.spawn(list(self.command))


def _normalise(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


@lru_cache(maxsize=1)
def installed() -> dict[str, App]:
    """Name -> App for everything visible in this session."""
    desktop = detect.desktop()
    table: dict[str, App] = {}
    if detect.is_macos():
        from ultron_unix.apps.macos_apps import scan as scan_bundles

        for key, bundle in scan_bundles().items():
            table.setdefault(
                key,
                App(
                    name=bundle.name,
                    path=bundle.path,
                    kind="bundle",
                    command=tuple(bundle.command()),
                    aliases=tuple(bundle.alias_names()),
                ),
            )
        return table

    from ultron_unix.apps.desktop_entries import scan as scan_entries

    for desktop_id, entry in scan_entries().items():
        if not entry.visible(desktop):
            continue
        table.setdefault(
            desktop_id.lower(),
            App(
                name=entry.name,
                path=entry.path,
                kind="desktop",
                command=tuple(entry.command()),
                terminal=entry.terminal,
                generic_name=entry.generic_name,
                aliases=tuple(entry.alias_names()),
            ),
        )
        table.setdefault(_normalise(entry.name) + ".desktop", table[desktop_id.lower()])
    return table


def reset() -> None:
    """Forget the cached app list (tests swap the install directories)."""
    clear = getattr(installed, "cache_clear", None)
    if clear is not None:
        clear()


def list_apps() -> list[App]:
    """Installed apps, alphabetical, deduplicated by name."""
    seen: dict[str, App] = {}
    for app in installed().values():
        seen.setdefault(app.name, app)
    return sorted(seen.values(), key=lambda app: app.name.lower())


def find(name: str) -> App | None:
    """The app the user meant by *name*.

    Whole-word matches win over substring matches, and a shorter name wins over
    a longer one, so "code" resolves to Code and not CodexBar.
    """
    wanted = _normalise(name)
    if not wanted:
        return None
    table = installed()
    for key, app in table.items():
        if wanted in {_normalise(alias) for alias in (key, app.name, *app.aliases)}:
            return app
    partials = [
        app
        for key, app in table.items()
        if wanted in _normalise(app.name)
        or any(wanted in _normalise(alias) for alias in app.aliases)
    ]
    if not partials:
        return None
    partials.sort(
        key=lambda app: (
            not re.search(rf"\b{re.escape(wanted)}\b", _normalise(app.name)),
            len(app.name),
        )
    )
    return partials[0]


def launch(app: App) -> None:
    app.launch()


def launch_by_name(name: str) -> App | None:
    """Find and launch; returns the app when it was found."""
    app = find(name)
    if app is not None:
        app.launch()
    return app


def open_path(path: str | Path) -> bool:
    """Open a file, folder or .desktop entry in its default application."""
    target = str(Path(path).expanduser())
    if detect.is_macos():
        return shell.run(["open", target], timeout=15).ok
    for argv in (["xdg-open", target], ["gio", "open", target], ["gio", "launch", target]):
        if shell.has(argv[0]) and shell.run(argv, timeout=15).ok:
            return True
    raise CommandMissing("xdg-open", "install xdg-utils so Ultron can open files and folders")


def open_url(url: str) -> bool:
    """Open a URL in the user's everyday browser."""
    if not url.lower().startswith(("http://", "https://")):
        raise PlatformError(f"refusing to open non-web URL {url!r}")
    if detect.is_macos() and shell.has("open"):
        return shell.run(["open", url], timeout=15).ok
    if shell.has("xdg-open"):
        return shell.run(["xdg-open", url], timeout=15).ok
    return webbrowser.open(url)


def search_url(query: str) -> str:
    from urllib.parse import quote_plus

    return f"https://www.google.com/search?q={quote_plus(query)}"


def applications_dirs() -> list[Path]:
    return paths.applications_dirs()
