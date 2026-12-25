"""Session and desktop detection decides every backend choice."""

from __future__ import annotations

import pytest

from ultron_unix import detect


def test_session_reads_xdg_session_type(linux, monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":0")
    assert detect.session() == detect.X11


def test_session_prefers_wayland_display(linux, monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert detect.session() == detect.WAYLAND


def test_session_is_headless_without_a_display(linux):
    assert detect.session() == detect.HEADLESS


def test_macos_session_is_always_quartz(desktop_env):
    desktop_env(session=detect.QUARTZ, desktop="aqua", os_name="darwin")
    assert detect.session() == detect.QUARTZ
    assert detect.is_macos() is True
    assert detect.is_supported() is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [("ubuntu:GNOME", "ubuntu"), ("GNOME", "gnome"), ("KDE", "kde"), ("", None)],
)
def test_desktop_from_current_desktop(linux, monkeypatch, value, expected):
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    if value:
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", value)
    monkeypatch.delenv("DESKTOP_SESSION", raising=False)
    if expected is None:
        assert detect.desktop() is None
    else:
        assert detect.desktop() == expected


def test_desktop_falls_back_to_compositor_variables(linux, monkeypatch):
    monkeypatch.setenv("SWAYSOCK", "/run/user/1000/sway-ipc.sock")
    assert detect.desktop() == "sway"


def test_summary_has_the_keys_the_doctor_needs(linux):
    summary = detect.summary()
    assert set(summary) == {
        "os",
        "machine",
        "session",
        "desktop",
        "distro",
        "macos_version",
        "python",
        "supported",
    }


def test_machine_normalises_arm(monkeypatch):
    monkeypatch.setattr("platform.machine", lambda: "aarch64")
    detect.machine.cache_clear()
    assert detect.machine() == "arm64"
    detect.machine.cache_clear()
