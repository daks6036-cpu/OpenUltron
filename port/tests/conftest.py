"""Shared fixtures: put the port on sys.path and give every test a fake shell."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PORT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PORT_ROOT.parent

for entry in (str(PORT_ROOT), str(REPO_ROOT / "src")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ultron_unix import shell  # noqa: E402 - after sys.path setup


class FakeShell:
    """Stand-in for :mod:`ultron_unix.shell`.

    *paths* maps a command name to its resolved location (``None`` = missing).
    *responses* maps the argv's first token to either a ``Result``, a callable
    receiving argv, or a plain string that becomes successful stdout.
    """

    def __init__(self) -> None:
        self.paths: dict[str, str | None] = {}
        self.responses: dict[str, object] = {}
        self.calls: list[list[str]] = []
        self.spawned: list[list[str]] = []

    def which(self, name: str) -> str | None:
        return self.paths.get(name)

    def has(self, name: str) -> bool:
        return self.which(name) is not None

    def run(self, argv, *, timeout=10.0, input=None, env=None, check=False):  # noqa: A002, ANN001
        self.calls.append(list(argv))
        handler = self.responses.get(argv[0])
        if handler is None:
            return shell.Result(False, 127, "", f"{argv[0]}: command not found")
        if callable(handler):
            handler = handler(argv)
        if isinstance(handler, shell.Result):
            return handler
        return shell.Result(True, 0, str(handler), "")

    def spawn(self, argv, *, env=None, cwd=None, quiet=True):  # noqa: ANN001
        self.spawned.append(list(argv))
        return None

    def install(self, monkeypatch, *, replace: dict[str, str | None] | None = None) -> "FakeShell":
        if replace:
            self.paths.update(replace)
        monkeypatch.setattr(shell, "which", self.which)
        monkeypatch.setattr(shell, "has", self.has)
        monkeypatch.setattr(shell, "run", self.run)
        monkeypatch.setattr(shell, "spawn", self.spawn)
        return self


@pytest.fixture
def fake_shell(monkeypatch) -> FakeShell:
    """A shell with no helpers installed and every command failing."""
    return FakeShell().install(monkeypatch)


@pytest.fixture(autouse=True)
def _reset_caches(monkeypatch, tmp_path):
    """Fresh caches and an isolated config/data/cache/state tree per test."""
    from ultron_unix import apps, capabilities, paths, windows
    from ultron_unix import input as input_pkg

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("ULTRON_UNIX_INPUT", raising=False)

    for module in (apps, input_pkg, windows):
        module.reset()
    paths.clear_cache()
    capabilities.refresh()
    yield
    for module in (apps, input_pkg, windows):
        module.reset()
    paths.clear_cache()
    capabilities.refresh()


@pytest.fixture
def linux(monkeypatch):
    """Force Linux detection so session/env tests do not depend on the runner OS."""
    monkeypatch.setattr("ultron_unix.detect.os_name", lambda: "linux")
    monkeypatch.setattr("ultron_unix.detect.is_linux", lambda: True)
    monkeypatch.setattr("ultron_unix.detect.is_macos", lambda: False)
    monkeypatch.setattr("ultron_unix.detect.is_supported", lambda: True)
    from ultron_unix import capabilities, paths

    paths.clear_cache()
    capabilities.refresh()
    return monkeypatch


@pytest.fixture
def desktop_env(monkeypatch):
    """A fake X11/GNOME session."""

    def apply(session: str = "x11", desktop: str = "gnome", os_name: str = "linux") -> None:
        monkeypatch.setattr("ultron_unix.detect.os_name", lambda: os_name)
        monkeypatch.setattr("ultron_unix.detect.is_linux", lambda: os_name == "linux")
        monkeypatch.setattr("ultron_unix.detect.is_macos", lambda: os_name == "darwin")
        monkeypatch.setattr("ultron_unix.detect.is_supported", lambda: os_name in {"linux", "darwin"})
        monkeypatch.setattr("ultron_unix.detect.session", lambda: session)
        monkeypatch.setattr("ultron_unix.detect.desktop", lambda: desktop)
        from ultron_unix import capabilities

        capabilities.refresh()

    return apply
