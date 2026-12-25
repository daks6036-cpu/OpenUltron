"""Installed macOS applications: scan ``*.app`` bundles and read their Info.plist."""

from __future__ import annotations

import plistlib
from dataclasses import dataclass
from pathlib import Path

from ultron_unix import paths


@dataclass(frozen=True)
class Bundle:
    """One installed ``.app``."""

    path: Path
    name: str
    bundle_id: str = ""
    executable: str = ""

    def command(self) -> list[str]:
        return ["open", "-a", str(self.path)]

    def alias_names(self) -> set[str]:
        names = {self.name, self.path.stem, self.bundle_id}
        return {name.strip().lower() for name in names if name and name.strip()}


def parse_bundle(path: Path) -> Bundle | None:
    if not path.is_dir() or path.suffix != ".app":
        return None
    info: dict = {}
    for candidate in (
        path / "Contents" / "Info.plist",
        path / "Contents" / "Resources" / "Info.plist",
    ):
        if candidate.exists():
            try:
                with candidate.open("rb") as handle:  # noqa: PTH123
                    info = plistlib.load(handle)
            except (OSError, plistlib.InvalidFileException, ValueError):
                info = {}
            break
    name = str(info.get("CFBundleDisplayName") or info.get("CFBundleName") or path.stem)
    return Bundle(
        path=path,
        name=name,
        bundle_id=str(info.get("CFBundleIdentifier", "")),
        executable=str(info.get("CFBundleExecutable", "")),
    )


def scan(dirs: list[Path] | None = None) -> dict[str, Bundle]:
    """All bundles keyed by lower-cased name; earlier directories win."""
    found: dict[str, Bundle] = {}
    for directory in dirs or paths.applications_dirs():
        if not directory.is_dir():
            continue
        for probe in sorted(directory.glob("*.app")):
            bundle = parse_bundle(probe)
            if bundle is None:
                continue
            found.setdefault(bundle.name.lower(), bundle)
            found.setdefault(probe.stem.lower(), bundle)
    return found
