"""Free disk space by deleting old temp files — the `clean_temp_files` tool."""

from __future__ import annotations

import os
import stat
import tempfile
from collections.abc import Iterator
from pathlib import Path

from ultron_unix import detect

DAY = 86400.0


def temp_dirs() -> list[Path]:
    """Temp directories worth cleaning, minus the current working directory."""
    if detect.is_macos():
        candidates = [Path(tempfile.gettempdir()), Path("/tmp")]
        user_temp = os.environ.get("TMPDIR")
        if user_temp:
            candidates.insert(0, Path(user_temp))
    else:
        candidates = [
            Path(os.environ[key]) for key in ("TMPDIR", "TMP", "TEMP") if os.environ.get(key)
        ]
        candidates.append(Path(tempfile.gettempdir()))
        candidates.append(Path("/tmp"))
        candidates.append(Path("/var/tmp"))
    cwd = Path.cwd().resolve()
    seen: dict[Path, None] = {}
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved == cwd or not path.exists():
            continue
        seen.setdefault(path, None)
    return list(seen)


def old_files(directory: Path, older_than: float) -> Iterator[tuple[Path, os.stat_result]]:
    """Regular files under *directory* untouched since *older_than* (epoch)."""
    for root, dirs, files in os.walk(directory):
        at_root = Path(root) == directory
        if at_root:
            # Hidden entries at the temp root can be live sockets, locks or
            # systemd's private dirs; skip them.
            dirs[:] = [name for name in dirs if not name.startswith(".")]
        for name in files:
            if at_root and name.startswith("."):
                continue
            path = Path(root) / name
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_mtime < older_than:
                yield path, info


def measure(older_than_hours: float = 24.0) -> tuple[int, int]:
    """(bytes, file count) reclaimable."""
    import time

    cutoff = time.time() - older_than_hours * 3600
    total = count = 0
    for directory in temp_dirs():
        for _path, info in old_files(directory, cutoff):
            total += info.st_size
            count += 1
    return total, count


def clean(older_than_hours: float = 24.0) -> tuple[int, int]:
    """Delete those files. Returns (bytes freed, files deleted)."""
    import time

    cutoff = time.time() - older_than_hours * 3600
    freed = deleted = 0
    for directory in temp_dirs():
        for path, info in old_files(directory, cutoff):
            try:
                os.remove(path)
            except OSError:
                continue  # in use or protected: leave it
            freed += info.st_size
            deleted += 1
    return freed, deleted
