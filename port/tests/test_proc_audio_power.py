"""Process helpers, volume/media, power and notifications."""

from __future__ import annotations

import pytest

from ultron_unix import audio, notify, power, proc


def test_idle_seconds_uses_xprintidle(monkeypatch, fake_shell, desktop_env):
    desktop_env(session="x11")
    fake_shell.install(monkeypatch, replace={"xprintidle": "/usr/bin/xprintidle"})
    fake_shell.responses["xprintidle"] = "45000\n"
    monkeypatch.setattr("ultron_unix.xlib.idle_seconds", lambda: None)

    assert proc.idle_seconds() == 45.0


def test_system_status_reports_the_same_fields_everywhere(desktop_env):
    desktop_env()
    status = proc.system_status()
    for key in ("cpu_pct", "ram_used_pct", "ram_free_gb", "disk_free_gb", "disk_used_pct", "top_apps_by_memory"):
        assert key in status
    assert status["ram_used_pct"] >= 0


def test_system_status_can_be_json_encoded(desktop_env):
    import json

    desktop_env()
    json.dumps(proc.system_status())  # would raise on a psutil object leaking through


def test_audio_reads_pactl(monkeypatch, fake_shell, desktop_env):
    desktop_env()
    fake_shell.install(monkeypatch, replace={"pactl": "/usr/bin/pactl"})
    fake_shell.responses["pactl"] = "Volume: front-left: 32768 /  50% / -18.06 dB\n"

    assert audio.get_volume() == 50
    assert audio.set_volume(150) == 100
    assert fake_shell.calls[-1] == ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "100%"]


def test_audio_missing_helper_raises_with_a_hint(desktop_env, fake_shell):
    desktop_env()
    with pytest.raises(Exception) as error:
        audio.get_volume()
    assert "pactl" in str(error.value)


def test_media_uses_playerctl(monkeypatch, fake_shell, desktop_env):
    desktop_env()
    fake_shell.install(monkeypatch, replace={"playerctl": "/usr/bin/playerctl"})
    fake_shell.responses["playerctl"] = ""

    assert audio.media("play_pause") == "Done."
    assert fake_shell.calls[-1] == ["playerctl", "play-pause"]


def test_media_rejects_unknown_verbs(desktop_env):
    desktop_env()
    with pytest.raises(Exception):
        audio.media("explode")


def test_volume_on_macos_uses_osascript(monkeypatch, fake_shell, desktop_env):
    desktop_env(session="quartz", desktop="aqua", os_name="darwin")
    fake_shell.install(monkeypatch, replace={"osascript": "/usr/bin/osascript"})
    fake_shell.responses["osascript"] = "42\n"

    assert audio.get_volume() == 42
    assert audio.set_volume(30) == 30
    assert fake_shell.calls[-1][:2] == ["osascript", "-e"]


def test_notify_send(monkeypatch, fake_shell, desktop_env):
    desktop_env()
    fake_shell.install(monkeypatch, replace={"notify-send": "/usr/bin/notify-send"})
    fake_shell.responses["notify-send"] = ""

    assert notify.send("Ultron", "Listening") is True
    assert fake_shell.calls[-1][:4] == ["notify-send", "-u", "normal", "-a"]


def test_notify_without_a_notifier_returns_false(desktop_env, fake_shell):
    desktop_env()
    assert notify.send("Ultron", "Listening") is False


def test_notify_on_macos_escapes_quotes(monkeypatch, fake_shell, desktop_env):
    desktop_env(session="quartz", desktop="aqua", os_name="darwin")
    fake_shell.install(monkeypatch, replace={"osascript": "/usr/bin/osascript"})
    fake_shell.responses["osascript"] = ""

    notify.send('He said "hi"', "line\nbreak")

    script = fake_shell.calls[-1][2]
    assert '\\"hi\\"' in script
    assert "\n" not in script


def test_lock_uses_loginctl(monkeypatch, fake_shell, desktop_env):
    desktop_env()
    fake_shell.install(monkeypatch, replace={"loginctl": "/usr/bin/loginctl"})
    fake_shell.responses["loginctl"] = ""

    assert power.lock() is True
    assert fake_shell.calls[-1] == ["loginctl", "lock-session"]


def test_brightness_uses_brightnessctl(monkeypatch, fake_shell, desktop_env):
    desktop_env()
    fake_shell.install(monkeypatch, replace={"brightnessctl": "/usr/bin/brightnessctl"})
    fake_shell.responses["brightnessctl"] = lambda argv: "3\n" if argv[1] == "get" else "10\n"

    assert power.get_brightness() == 30
    assert power.set_brightness(0) == 1
