"""The console launcher: checks, running copies, start/follow, shortcuts.

Hermetic: no display, no Ultron install and no real child process.
"""

from __future__ import annotations

import io
import socket
from pathlib import Path

import pytest

from ultron_unix import launcher

pytestmark = pytest.mark.usefixtures("linux")


class FakeProcess:
    """Stand-in for psutil.Process."""

    def __init__(self, pid: int = 4242, cmdline: list[str] | None = None, code: int | None = None):
        self.pid = pid
        self._cmdline = cmdline if cmdline is not None else ["python", "-m", "ultron.ultron_desktop"]
        self.returncode = code
        self.terminated = False
        self.killed = False

    def cmdline(self) -> list[str]:
        return self._cmdline

    def poll(self):
        return self.returncode

    def create_time(self) -> float:
        import time

        return time.time() - 5

    def is_running(self) -> bool:
        return self.returncode is None and not (self.terminated or self.killed)

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


def test_desktop_entry_is_a_valid_freedesktop_launcher():
    text = launcher.desktop_entry_text()
    assert text.startswith("[Desktop Entry]")
    assert "Type=Application" in text
    assert "Name=Ultron" in text
    assert f"Exec={launcher.sys.executable} -m ultron_unix.launcher" in text
    assert f"Path={launcher.ROOT}" in text
    assert text.endswith("\n")


def test_install_shortcuts_writes_menu_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    made = launcher.install_shortcuts()
    assert made, "an app-menu entry must be written"
    entry = tmp_path / "applications" / launcher.DESKTOP_FILE
    assert entry.is_file()
    assert entry.stat().st_mode & 0o111, "a launcher must be executable"


def test_shortcut_paths_are_platform_appropriate(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    paths = launcher.shortcut_paths()
    assert any("applications" in path.parts for path in paths)
    assert all(isinstance(path, Path) for path in paths)


def test_checks_cover_ai_local_and_install(monkeypatch):
    first_run = pytest.importorskip("ultron.first_run")
    monkeypatch.setattr(first_run, "omniroute_installed", lambda: False)
    monkeypatch.setattr(first_run, "ollama_models", lambda url: ["qwen3.5:2b"])
    monkeypatch.setattr(first_run, "ollama_url", lambda text=None: text or "http://x:11434")
    monkeypatch.setattr(first_run, "has_model", lambda models, wanted: wanted in models)
    checks = launcher.check_ai({}) + launcher.check_local({}) + launcher.check_install()
    text = " ".join(check.text for check in checks)
    assert "No cloud AI set up" in text
    assert "Ollama at" in text
    assert "Local model" in text
    # Every failing check has to say what to do about it.
    for check in checks:
        if not check.ok:
            assert check.fix, check.text


def test_local_check_without_ollama_says_how_to_start_it(monkeypatch):
    first_run = pytest.importorskip("ultron.first_run")
    monkeypatch.setattr(first_run, "ollama_models", lambda url: None)
    monkeypatch.setattr(first_run, "ollama_url", lambda text=None: "http://127.0.0.1:11434")
    checks = launcher.check_local({})
    assert len(checks) == 1 and not checks[0].ok
    assert "ollama.com" in checks[0].fix


def test_report_prints_fix_lines(capsys):
    launcher.report([launcher.Check(True, "AI: ollama"), launcher.Check(False, "no UI", "build it")])
    out = capsys.readouterr().out
    assert "[OK] AI: ollama" in out
    assert "[!] no UI" in out and "build it" in out
    assert "1 ok, 1 to look at" in out


def test_listening_ports_finds_only_open_ones():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert launcher.listening_ports([port]) == [port]
        assert launcher.listening_ports([65534]) == []
    finally:
        server.close()


def test_desktop_processes_matches_only_the_desktop_app(monkeypatch):
    psutil = pytest.importorskip("psutil")
    mine = FakeProcess(pid=1, cmdline=["python", "-m", "ultron_unix.launcher"])
    desktop = FakeProcess(pid=2)
    monkeypatch.setattr(psutil, "process_iter", lambda: [mine, desktop])
    found = launcher.desktop_processes()
    assert [process.pid for process in found] == [2]


def test_new_lines_only_returns_whole_lines(tmp_path):
    log = tmp_path / "desktop.log"
    log.write_text("one\ntwo\nthr", encoding="utf-8")
    lines, offset = launcher.new_lines(log, 0)
    assert lines == ["one", "two"]
    assert offset == len("one\ntwo\n")
    with log.open("a", encoding="utf-8") as handle:
        handle.write("ee\n")
    lines, _ = launcher.new_lines(log, offset)
    assert lines == ["three"]


def test_new_lines_missing_file_is_not_an_error(tmp_path):
    assert launcher.new_lines(tmp_path / "absent.log", 0) == ([], 0)


def test_follow_reports_progress_then_success(tmp_path, monkeypatch, capsys):
    log = tmp_path / "desktop.log"
    log.write_text(
        "2026-01-01 00:00:00,000 INFO ultron.x: Starting Ultron server\n"
        "2026-01-01 00:00:01,000 INFO ultron.x: Ears ready\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(launcher, "server_up", lambda port=8000: True)
    monkeypatch.setattr(launcher.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(launcher.time, "time", _countdown())
    proc = FakeProcess(code=None)
    assert launcher.follow(proc, log, 0) is True
    out = capsys.readouterr().out
    assert "Starting the Ultron server" in out
    assert "The Ultron server is up." in out


def test_follow_gives_up_when_the_app_exits(tmp_path, monkeypatch, capsys):
    log = tmp_path / "desktop.log"
    log.write_text("2026-01-01 00:00:00,000 ERROR ultron.x: Ultron isn't running\n")
    monkeypatch.setattr(launcher, "server_up", lambda port=8000: False)
    proc = FakeProcess(code=3)
    assert launcher.follow(proc, log, 0) is False
    out = capsys.readouterr().out
    assert "Ultron isn't running" in out


def test_show_log_tail_prints_the_last_lines(tmp_path, capsys):
    log = tmp_path / "desktop.log"
    log.write_text("\n".join(f"line {n}" for n in range(40)) + "\n")
    launcher.show_log_tail(log, 0)
    out = capsys.readouterr().out
    assert "Last lines of" in out
    assert "line 39" in out and "line 0" not in out
    assert len(out.splitlines()) < 20


def test_start_app_detaches_and_uses_the_ui_module(monkeypatch):
    seen: dict = {}

    class FakePopen:
        def __init__(self, argv, **kwargs):
            seen["argv"] = argv
            seen.update(kwargs)

    monkeypatch.setattr(launcher.subprocess, "Popen", FakePopen)
    launcher.start_app()
    assert seen["argv"][1:] == ["-m", "ultron.ultron_desktop", "--open"]
    assert seen["start_new_session"] is True, "closing the terminal must not kill Ultron"
    assert seen["stdin"] == launcher.subprocess.DEVNULL


def test_headless_run_explains_the_server_instead(monkeypatch, capsys):
    monkeypatch.setattr(launcher.detect, "has_display", lambda: False)
    first_run = pytest.importorskip("ultron.first_run")
    monkeypatch.setattr(first_run, "ensure", lambda **kwargs: None)
    monkeypatch.setattr(first_run, "read_keys", lambda: {})
    monkeypatch.setattr(first_run, "ollama_models", lambda url: None)
    monkeypatch.setattr(first_run, "omniroute_installed", lambda: False)
    monkeypatch.setattr(first_run, "ollama_url", lambda text=None: "http://127.0.0.1:11434")
    code = launcher.main([])
    out = capsys.readouterr().out
    assert code == 1
    assert "ultron-unix server run" in out


def test_no_start_stops_after_the_checks(monkeypatch, capsys):
    first_run = pytest.importorskip("ultron.first_run")
    monkeypatch.setattr(first_run, "ensure", lambda **kwargs: None)
    monkeypatch.setattr(first_run, "read_keys", lambda: {})
    monkeypatch.setattr(first_run, "ollama_models", lambda url: ["qwen3.5:2b"])
    monkeypatch.setattr(first_run, "ollama_url", lambda text=None: "http://127.0.0.1:11434")
    monkeypatch.setattr(first_run, "has_model", lambda models, wanted: True)
    monkeypatch.setattr(first_run, "omniroute_installed", lambda: True)
    assert launcher.main(["--no-start"]) == 0
    assert "Checking..." in capsys.readouterr().out


def test_shortcut_action_reports_where_it_went(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert launcher.main(["--shortcut"]) == 0
    out = capsys.readouterr().out
    assert "[OK]" in out and launcher.DESKTOP_FILE in out


def test_summary_is_json_ready():
    payload = launcher.summary()
    assert set(payload) >= {"display", "session", "root", "log", "capabilities"}
    assert isinstance(payload["display"], bool)


class _countdown:
    """Fake clock that advances a second per call, so loops terminate."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_follow_times_out_with_a_reason(tmp_path, monkeypatch, capsys):
    log = tmp_path / "desktop.log"
    log.write_text("")
    clock = _countdown()
    monkeypatch.setattr(launcher.time, "time", clock)
    monkeypatch.setattr(launcher.time, "sleep", clock.sleep)
    monkeypatch.setattr(launcher, "server_up", lambda port=8000: False)
    proc = FakeProcess(code=None)
    assert launcher.follow(proc, log, 0) is False
    out = capsys.readouterr().out
    assert "didn't come up within" in out
    assert isinstance(io.StringIO(out), io.StringIO)
