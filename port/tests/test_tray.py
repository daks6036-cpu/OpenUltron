"""The desktop shell: settings, service supervision, window, autostart, tray.

Hermetic: no display, no pystray/Pillow, no real server. The headless paths are
the ones a server install hits, so they get the most attention.
"""

from __future__ import annotations

import json
import socket

import pytest

from ultron_unix import tray
from ultron_unix.errors import UnsupportedFeature

pytestmark = pytest.mark.usefixtures("linux")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_settings_defaults_and_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from ultron_unix import paths

    paths.clear_cache()
    assert tray.load_settings() == tray.DEFAULTS
    tray.save_settings({**tray.DEFAULTS, "autostart": True})
    stored = json.loads(tray.settings_file().read_text(encoding="utf-8"))
    assert stored["autostart"] is True
    assert tray.settings_file().stat().st_mode & 0o077 == 0
    paths.clear_cache()


def test_broken_settings_file_falls_back_to_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from ultron_unix import paths

    paths.clear_cache()
    target = tray.settings_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{not json", encoding="utf-8")
    assert tray.load_settings() == tray.DEFAULTS
    paths.clear_cache()


def test_unknown_settings_keys_are_dropped(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from ultron_unix import paths

    paths.clear_cache()
    target = tray.settings_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"orb": False, "surprise": 1}), encoding="utf-8")
    loaded = tray.load_settings()
    assert loaded["orb"] is False
    assert "surprise" not in loaded
    paths.clear_cache()


def test_port_open_detects_a_listener():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        assert tray.port_open(port) is True
        assert tray.port_open(free_port()) is False
    finally:
        listener.close()


def test_pick_port_honours_the_environment(monkeypatch):
    monkeypatch.setenv("ULTRON_API_PORT", "8123")
    assert tray.pick_port(8000, tray.is_ultron, "ULTRON_API_PORT") == 8123


def test_pick_port_moves_past_a_busy_one():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        chosen = tray.pick_port(port, lambda candidate: False, "ULTRON_API_PORT_UNUSED")
        assert chosen != port
        assert port < chosen <= port + 20
    finally:
        listener.close()


def test_ultron_command_uses_this_interpreter(monkeypatch, tmp_path):
    command = tray.ultron_command()
    assert command[-2:] == ["-m", "ultron.cli"]
    assert command[0].endswith(("python", "python3", "python3.11", "python3.12", "python3.13"))


def test_ensure_services_reports_a_server_that_never_listens(monkeypatch):
    class Dead:
        returncode = 1

        def poll(self):
            return 1

    monkeypatch.setattr(tray, "port_open", lambda *args, **kwargs: False)
    monkeypatch.setattr(tray, "spawn", lambda *args, **kwargs: Dead())
    monkeypatch.setattr(tray, "_children", [])
    problems = tray.ensure_services(timeout_s=5)
    assert problems and "stopped while starting" in problems[0]


def test_ensure_services_succeeds_when_something_listens(monkeypatch):
    monkeypatch.setattr(tray, "port_open", lambda *args, **kwargs: True)
    assert tray.ensure_services() == []


def test_stop_services_terminates_children(monkeypatch):
    class Child:
        def __init__(self):
            self.terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

    child = Child()
    monkeypatch.setattr(tray, "_children", [child])
    tray.stop_services()
    assert child.terminated is True


def test_open_hud_opens_the_local_server(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(tray, "port_open", lambda *args, **kwargs: True)
    monkeypatch.setattr(tray.webbrowser, "open", lambda url: seen.setdefault("url", url))
    url = tray.open_hud(8042)
    assert url == "http://127.0.0.1:8042/"
    assert seen["url"] == url


def test_open_hud_falls_back_to_the_dev_server(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(tray, "port_open", lambda *args, **kwargs: False)
    monkeypatch.setenv("ULTRON_HUD_URL", "http://localhost:5199/ultron")
    monkeypatch.setattr(tray.webbrowser, "open", lambda url: seen.setdefault("url", url))
    assert tray.open_hud(8050) == "http://localhost:5199/ultron"


def test_open_hud_without_a_browser_says_so(monkeypatch):
    monkeypatch.setattr(tray, "port_open", lambda *args, **kwargs: True)

    def boom(url):
        raise RuntimeError("no browser")

    monkeypatch.setattr(tray.webbrowser, "open", boom)
    with pytest.raises(UnsupportedFeature) as error:
        tray.open_hud(8060)
    assert "open http://127.0.0.1:8060/" in str(error.value)


def test_autostart_entry_is_written_and_removed(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from ultron_unix import paths

    paths.clear_cache()
    tray.set_autostart(True)
    entry = tray.autostart_path()
    body = entry.read_text(encoding="utf-8")
    assert body.startswith("[Desktop Entry]")
    assert "ultron_unix.tray --open" in body
    assert tray.autostart_on() is True
    tray.set_autostart(False)
    assert not entry.exists()
    assert tray.autostart_on() is False
    paths.clear_cache()


def test_app_status_and_unavailable_list():
    app = tray.UltronApp()
    assert app.status() in ("Ultron is running", "Ultron is stopped")
    reasons = app.unavailable()
    assert reasons, "a headless box must report what it cannot do"
    assert any("no display" in reason for reason in reasons)


def test_app_run_refuses_headless_with_a_way_out(monkeypatch):
    monkeypatch.setattr(tray.detect, "has_display", lambda: False)
    app = tray.UltronApp()
    with pytest.raises(UnsupportedFeature) as error:
        app.run()
    message = str(error.value)
    assert "server run" in message, "the error must point at the headless option"


def test_app_quit_is_safe_without_an_icon(monkeypatch):
    monkeypatch.setattr(tray, "_children", [])
    app = tray.UltronApp()
    app.quit()
    assert app._running.is_set() is False


def test_toggle_autostart_persists_the_choice(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from ultron_unix import paths

    paths.clear_cache()
    app = tray.UltronApp()
    app.toggle_autostart()
    assert tray.autostart_on() is True
    assert json.loads(tray.settings_file().read_text())["autostart"] is True
    app.toggle_autostart()
    assert tray.autostart_on() is False
    paths.clear_cache()


def test_status_command_prints_the_matrix(capsys):
    assert tray.main(["--status"]) == 0
    out = capsys.readouterr().out
    assert "Ultron is" in out
    assert "unavailable" in out


def test_install_command_writes_the_login_entry(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from ultron_unix import paths

    paths.clear_cache()
    assert tray.main(["--install"]) == 0
    assert tray.autostart_on() is True
    assert "login entry" in capsys.readouterr().out
    paths.clear_cache()


def test_headless_start_exits_one_with_advice(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from ultron_unix import paths

    paths.clear_cache()
    monkeypatch.setattr(tray.detect, "has_display", lambda: False)
    assert tray.main(["--no-services"]) == 1
    assert "server run" in capsys.readouterr().out
    paths.clear_cache()


def test_summary_is_json_ready():
    payload = tray.summary()
    assert {"display", "session", "autostart", "api_port", "problems"} <= set(payload)
    assert isinstance(payload["problems"], list)
