"""Backend selection and the pure key-combo parsing each backend needs."""

from __future__ import annotations

import pytest

from ultron_unix import input as input_pkg
from ultron_unix import quartz, xlib
from ultron_unix.input.base import RecordingBackend
from ultron_unix.input.wayland import _ydotool_combo


def test_recording_backend_records_every_call():
    backend = RecordingBackend()
    backend.move(10, 20)
    backend.click(10, 20, double=True)
    backend.scroll(-3)
    backend.drag((0, 0), (5, 5))
    backend.press("ctrl+s")
    backend.type_text("hello")

    assert [call[0] for call in backend.calls] == [
        "move",
        "click",
        "scroll",
        "drag",
        "press",
        "type_text",
    ]
    assert backend.position() == (5, 5)


def test_env_override_selects_the_recording_backend(monkeypatch, desktop_env):
    desktop_env(session="x11")
    monkeypatch.setenv("ULTRON_UNIX_INPUT", "recording")
    input_pkg.reset()
    assert input_pkg.backend().name == "recording"


def test_x11_session_selects_the_x11_backend(desktop_env):
    desktop_env(session="x11")
    input_pkg.reset()
    assert input_pkg.backend().name == "x11"


def test_macos_session_selects_the_quartz_backend(desktop_env):
    desktop_env(session="quartz", desktop="aqua", os_name="darwin")
    input_pkg.reset()
    assert input_pkg.backend().name == "quartz"


def test_wayland_session_selects_the_wayland_backend(desktop_env):
    desktop_env(session="wayland", desktop="gnome")
    input_pkg.reset()
    assert input_pkg.backend().name == "wayland"


def test_headless_session_refuses_to_point_at_nothing(desktop_env):
    desktop_env(session="headless", desktop="")
    input_pkg.reset()
    with pytest.raises(Exception) as error:
        input_pkg.backend()
    assert "no display server" in str(error.value)


@pytest.mark.parametrize(
    ("combo", "mods", "key"),
    [
        ("ctrl+s", ["ctrl"], "s"),
        ("Ctrl+Shift+T", ["ctrl", "shift"], "t"),
        ("alt-F4", ["alt"], "F4"),
        ("super+space", ["super"], "space"),
        ("R", ["shift"], "r"),
    ],
)
def test_parse_combo(combo, mods, key):
    assert xlib.parse_combo(combo) == (mods, key)


@pytest.mark.parametrize(
    ("char", "keysym", "shift"),
    [("a", "a", False), ("A", "a", True), ("!", "exclam", True), ("7", "7", False), ("\n", "Return", False)],
)
def test_keysym_mapping(char, keysym, shift):
    assert xlib.keysym_name(char) == (keysym, shift)


def test_named_keys_map_to_their_keysyms():
    assert xlib.keysym_name("Escape") == ("Escape", False)
    assert xlib.keysym_name("f12") == ("F12", False)


def test_macos_keycodes_cover_letters_and_chords():
    assert quartz.KEYCODES["a"] == 0
    assert quartz.KEYCODES["return"] == 36
    flags, key = quartz.parse_combo("cmd+shift+4")
    assert key == "4"
    assert flags == quartz.FLAG_COMMAND | quartz.FLAG_SHIFT


def test_unknown_macos_modifier_is_rejected():
    with pytest.raises(Exception):
        quartz.parse_combo("hyper+a")


def test_ydotool_combo_folds_shift_into_uppercase_letters():
    assert _ydotool_combo("ctrl+T") == "ctrl+shift+t"
    assert _ydotool_combo("cmd+v") == "super+v"
