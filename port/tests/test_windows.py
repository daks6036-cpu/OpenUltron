"""Window discovery and focus, one test per backend."""

from __future__ import annotations

import json

import pytest

from ultron_unix import windows
from ultron_unix.windows.base import RecordingWindows, Window
from ultron_unix.windows.kde import KdeWindows
from ultron_unix.windows.sway import SwayWindows
from ultron_unix.windows.x11 import X11Windows

SWAY_TREE = {
    "type": "root",
    "nodes": [
        {
            "type": "con",
            "name": "Firefox",
            "id": 42,
            "pid": 1234,
            "app_id": "firefox",
            "focused": False,
            "rect": {"x": 0, "y": 0, "width": 1200, "height": 800},
            "nodes": [],
            "floating_nodes": [],
        },
        {
            "type": "con",
            "name": "Terminal",
            "id": 43,
            "pid": 99,
            "app_id": "foot",
            "focused": True,
            "rect": {"x": 10, "y": 20, "width": 800, "height": 600},
            "nodes": [],
            "floating_nodes": [],
        },
    ],
    "floating_nodes": [],
}


def test_x11_parses_wmctrl_and_the_active_window(monkeypatch, fake_shell, desktop_env):
    desktop_env()
    fake_shell.install(
        monkeypatch, replace={"wmctrl": "/usr/bin/wmctrl", "xprop": "/usr/bin/xprop"}
    )
    fake_shell.responses["wmctrl"] = "0x01e00003  0 4242  100  200  1280  800  host Firefox — GitHub\n"
    fake_shell.responses["xprop"] = lambda argv: (
        "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x1e00003\n"
        if argv[1] == "-root"
        else 'WM_CLASS(STRING) = "Navigator", "firefox"\n'
    )

    found = X11Windows().list()

    assert len(found) == 1
    window = found[0]
    # ids are normalised so 0x01e00003 and 0x1e00003 compare equal
    assert window.id == "0x1e00003"
    assert window.title == "Firefox — GitHub"
    assert window.app == "firefox"
    assert window.pid == 4242
    assert window.rect == (100, 200, 1280, 800)
    assert window.focused is True


def test_x11_focus_prefers_wmctrl(monkeypatch, fake_shell, desktop_env):
    desktop_env()
    fake_shell.install(
        monkeypatch, replace={"wmctrl": "/usr/bin/wmctrl", "xprop": "/usr/bin/xprop"}
    )
    fake_shell.responses["wmctrl"] = ""
    backend = X11Windows()
    assert backend.focus(Window(id="0x1")) is True
    assert fake_shell.calls[-1] == ["wmctrl", "-ia", "0x1"]


def test_sway_tree_is_walked_and_sorted(monkeypatch, fake_shell, desktop_env):
    desktop_env(session="wayland", desktop="sway")
    fake_shell.install(monkeypatch, replace={"swaymsg": "/usr/bin/swaymsg"})
    fake_shell.responses["swaymsg"] = json.dumps(SWAY_TREE)

    found = SwayWindows().list()

    assert [window.title for window in found] == ["Terminal", "Firefox"]
    assert found[0].focused is True
    assert found[0].rect == (10, 20, 800, 600)
    assert SwayWindows().focus(found[1]) is True
    assert fake_shell.calls[-1] == ["swaymsg", "[con_id=42]", "focus"]


def test_kde_uses_kdotool(monkeypatch, fake_shell, desktop_env):
    desktop_env(session="wayland", desktop="kde")
    fake_shell.install(monkeypatch, replace={"kdotool": "/usr/bin/kdotool"})

    def handler(argv):
        if argv[1] == "getactivewindow":
            return "111\n"
        if argv[1] == "search":
            return "111\n"
        if argv[1] == "getwindowname":
            return "Dolphin\n"
        if argv[1] == "getwindowgeometry":
            return "WINDOW=111\nX=5\nY=6\nWIDTH=900\nHEIGHT=700\n"
        return ""

    fake_shell.responses["kdotool"] = handler

    found = KdeWindows().list()

    assert found[0].title == "Dolphin"
    assert found[0].focused is True
    assert found[0].rect == (5, 6, 900, 700)


def test_backend_selection_per_desktop(monkeypatch, desktop_env):
    desktop_env(session="x11", desktop="gnome")
    assert windows.backend().name == "x11"
    windows.reset()

    desktop_env(session="wayland", desktop="sway")
    assert windows.backend().name == "sway"
    windows.reset()

    desktop_env(session="wayland", desktop="kde")
    assert windows.backend().name == "kde"
    windows.reset()

    desktop_env(session="quartz", desktop="aqua", os_name="darwin")
    assert windows.backend().name == "quartz"


def test_unsupported_session_raises_with_a_reason(desktop_env):
    desktop_env(session="wayland", desktop="gnome")
    with pytest.raises(Exception) as error:
        windows.backend().list()
    assert "no window backend" in str(error.value)


def _recording(monkeypatch, *windows_list: Window) -> RecordingWindows:
    recorder = RecordingWindows(windows=list(windows_list))
    monkeypatch.setattr(windows, "backend", lambda: recorder)
    return recorder


def test_find_prefers_the_focused_then_the_largest_window(monkeypatch, desktop_env):
    desktop_env()
    small = Window(id="a", title="Firefox — mail", app="firefox", rect=(0, 0, 400, 300))
    large = Window(id="b", title="Firefox — GitHub", app="firefox", rect=(0, 0, 1600, 900))
    _recording(monkeypatch, large, small)

    assert windows.find(app="firefox").id == "b"
    assert windows.find(title="mail").id == "a"
    assert windows.find(app="chrome") is None


def test_focus_app_and_switch_to_tab(monkeypatch, desktop_env):
    desktop_env()
    browser = Window(id="w1", title="GitHub — Mozilla Firefox", app="firefox")
    other = Window(id="w2", title="Notes", app="gedit")
    recorder = _recording(monkeypatch, browser, other)

    assert windows.focus_app("firefox") is True
    assert windows.switch_to_tab("github.com") is True
    assert recorder.focused == ["w1", "w1"]
    assert windows.switch_to_tab("ab") is False


def test_app_window_returns_none_when_not_running(monkeypatch, desktop_env):
    desktop_env()
    _recording(monkeypatch)
    assert windows.app_window("firefox") is None
