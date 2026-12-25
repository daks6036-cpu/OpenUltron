"""Temp cleanup: only old regular files, never the current directory."""

from __future__ import annotations

import os
import time

from ultron_unix import cleanup


def _make(directory, name: str, *, age_days: float, hidden: bool = False):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"x" * 1024)
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


def test_temp_dirs_skip_the_current_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert tmp_path.resolve() not in [path.resolve() for path in cleanup.temp_dirs()]


def test_measure_and_clean_only_touch_old_files(monkeypatch, tmp_path):
    temp = tmp_path / "temp"
    monkeypatch.setattr(cleanup, "temp_dirs", lambda: [temp])
    old = _make(temp, "old.txt", age_days=3)
    fresh = _make(temp, "fresh.txt", age_days=0)
    hidden = _make(temp, ".socket", age_days=3)

    size, count = cleanup.measure()
    assert count == 1 and size == 1024

    freed, deleted = cleanup.clean()
    assert (freed, deleted) == (1024, 1)
    assert not old.exists()
    assert fresh.exists()
    assert hidden.exists()


def test_hidden_entries_at_the_temp_root_are_skipped(monkeypatch, tmp_path):
    temp = tmp_path / "temp"
    monkeypatch.setattr(cleanup, "temp_dirs", lambda: [temp])
    nested = temp / ".cache" / "app"
    _make(nested, "old.log", age_days=5)

    _size, count = cleanup.measure()

    # Hidden entries at the temp root can be live sockets, locks or private
    # runtime dirs, so both hidden files and hidden directories are skipped.
    assert count == 0
