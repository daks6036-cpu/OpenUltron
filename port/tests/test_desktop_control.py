"""Desktop control: find a control, click it, and stop before anything risky.

No real desktop: a recording window manager, a fixed element list and the
recording input backend stand in for X11/macOS.
"""

from __future__ import annotations

import pytest

from ultron_unix import detect, elements, input, windows
from ultron_unix.compat import desktop_control as dc
from ultron_unix.elements import Element, RecordingElements
from ultron_unix.input.base import RecordingBackend
from ultron_unix.windows.base import RecordingWindows, Window


def clicks(recorder) -> list[tuple[int, int]]:
    """Where each click landed, in order."""
    return [(call[1][0], call[1][1]) for call in recorder.calls if call[0] == "click"]


FIREFOX = Window(id="0x1", title="Settings — Firefox", app="firefox", rect=(100, 100, 1000, 800))
HUD = Window(id="0x9", title="Ultron", app="ultron", rect=(0, 0, 400, 300))


@pytest.fixture
def desk(monkeypatch):
    """A display with one browser window and a fixed set of controls."""
    monkeypatch.setattr(detect, "has_display", lambda: True)
    windows.reset()
    elements.reset()
    input.reset()
    manager = RecordingWindows(windows=[FIREFOX, HUD])
    controls = RecordingElements(
        elements=[
            Element("Search settings", "Entry", 400, 180, w=300, h=30),
            Element("Privacy & Security", "Button", 500, 300, w=160, h=40),
            Element("Delete all cookies", "Button", 500, 600, w=200, h=40),
        ]
    )
    recorder = RecordingBackend()
    monkeypatch.setattr(windows, "backend", lambda: manager)
    monkeypatch.setattr(elements, "backend", lambda: controls)
    monkeypatch.setattr(input, "backend", lambda: recorder)
    monkeypatch.setattr(dc, "_picture", lambda window: None)
    dc._SHOWN.clear()
    dc._HWNDS.clear()
    yield manager, controls, recorder
    windows.reset()
    elements.reset()
    input.reset()


def test_tools_match_upstream_names():
    assert dc.NAMES == {
        "desktop_click",
        "desktop_drag",
        "desktop_elements",
        "desktop_keys",
        "desktop_point",
        "desktop_scroll",
        "desktop_type",
    }
    assert len(dc.TOOLS) == 7


def test_elements_are_numbered_and_text_is_included(desk):
    page = dc.run("desktop_elements", {"app": "firefox"}, "")["page"]
    assert page["window"] == "Settings — Firefox"
    assert page["elements"][0] == "#1 Entry Search settings"
    assert page["elements"][1] == "#2 Button Privacy & Security"


def test_click_by_number_clicks_that_control(desk):
    manager, _controls, recorder = desk
    dc.run("desktop_elements", {"app": "firefox"}, "")
    assert dc.run("desktop_click", {"id": 2, "app": "firefox"}, "") == (
        "Clicked “Privacy & Security” in Settings — Firefox, but nothing on the screen changed."
    )
    assert clicks(recorder) == [(500, 300)]
    assert manager.focused == ["0x1"]


def test_click_by_name_takes_the_tightest_match(desk):
    _manager, _controls, recorder = desk
    dc.run("desktop_click", {"name": "privacy", "app": "firefox"}, "")
    assert clicks(recorder) == [(500, 300)]


def test_a_destructive_click_is_only_prepared(desk):
    _manager, _controls, recorder = desk
    dc.run("desktop_elements", {"app": "firefox"}, "")
    answer = dc.run("desktop_click", {"id": 3, "app": "firefox"}, "clear my cookies")
    assert set(answer) == {"confirm", "action", "args"}
    assert answer["action"] == "click"
    assert "delete" in answer["confirm"]
    assert recorder.calls == [], "nothing happens before the user says yes"
    assert dc.execute("click", {**answer["args"], "at": [500, 600]}).startswith(
        "Clicked “Delete all cookies”"
    )
    assert clicks(recorder) == [(500, 600)]


def test_a_number_that_moved_is_refused(desk):
    _manager, controls, _recorder = desk
    dc.run("desktop_elements", {"app": "firefox"}, "")
    controls.elements[1] = Element("Privacy & Security", "Button", 500, 420, w=160, h=40)
    assert "no longer there" in dc.run("desktop_click", {"id": 2, "app": "firefox"}, "")


def test_an_unknown_name_says_what_to_try(desk):
    answer = dc.run("desktop_click", {"name": "Nothing like this", "app": "firefox"}, "")
    assert "couldn't find" in answer and "desktop_point" in answer


def test_typing_goes_through_the_keyboard(desk):
    _manager, _controls, recorder = desk
    assert dc.run(
        "desktop_type", {"text": "cookies", "field": "Search settings", "app": "firefox"}, ""
    ) == "Typed into Search settings."
    assert clicks(recorder) == [(400, 180)]
    assert ("type_text", ("cookies",), {}) in recorder.calls


def test_typing_never_enters_a_password(desk):
    _manager, controls, recorder = desk
    controls.elements.append(Element("Password", "TextField", 700, 500, w=200, h=30, password=True))
    assert "don't type passwords" in dc.run(
        "desktop_type", {"text": "hunter2", "field": "Password", "app": "firefox"}, ""
    )
    assert not [call for call in recorder.calls if call[0] == "type_text"]


def test_typing_a_password_named_field_is_refused_outright(desk):
    assert "don't type passwords" in dc.run(
        "desktop_type", {"text": "1234", "field": "PIN code", "app": "firefox"}, ""
    )


def test_multi_line_text_breaks_lines_instead_of_sending(desk):
    _manager, controls, recorder = desk
    controls.elements.append(Element("Send", "Button", 900, 700))
    controls.focus = Element("Message", "Entry", 400, 700)
    dc.run("desktop_type", {"text": "one\ntwo", "app": "firefox"}, "")
    typed = [(call[0], call[1]) for call in recorder.calls if call[0] in ("type_text", "press")]
    assert typed == [
        ("type_text", ("one",)),
        ("press", ("shift+enter",)),
        ("type_text", ("two",)),
    ]


def test_risky_keys_are_prepared_first(desk):
    answer = dc.run("desktop_keys", {"keys": "alt+f4", "app": "firefox"}, "")
    assert answer["action"] == "keys" and "close" in answer["confirm"]
    assert dc.run("desktop_keys", {"keys": "f5", "app": "firefox"}, "") == (
        "Pressed f5 in Settings — Firefox."
    )


def test_key_aliases_cannot_slip_past_the_risky_check(desk):
    assert dc._risky_combo("alt+f4")
    assert dc._risky_combo("f4+alt")
    assert dc._risky_combo("control+w")
    assert dc._risky_combo("shift+del")
    assert not dc._risky_combo("ctrl+s")


def test_enter_in_a_message_box_is_prepared(desk):
    _manager, controls, recorder = desk
    controls.focus = Element("Message", "Entry", 400, 700)
    controls.elements.append(Element("Send", "Button", 900, 700))
    answer = dc.run("desktop_keys", {"keys": "enter", "app": "firefox"}, "")
    assert answer["action"] == "keys"
    assert "may send" in answer["confirm"]
    assert not [call for call in recorder.calls if call[0] == "press"]


def test_enter_in_a_search_box_is_free(desk):
    _manager, controls, recorder = desk
    controls.focus = Element("Search settings", "Entry", 400, 180)
    dc.run("desktop_keys", {"keys": "enter", "app": "firefox"}, "")
    assert recorder.calls[-1] == ("press", ("enter",), {})


def test_scroll_uses_the_window_centre(desk):
    _manager, _controls, recorder = desk
    assert dc.run("desktop_scroll", {"direction": "down", "steps": 2, "app": "firefox"}, "") == (
        "Scrolled down in Settings — Firefox."
    )
    assert recorder.calls[-1] == ("scroll", (2,), {"x": 600, "y": 500})


def test_horizontal_scroll_degrades_with_a_reason(desk):
    _manager, _controls, _recorder = desk

    def no_sideways(steps, *, x=None, y=None):
        from ultron_unix.errors import UnsupportedFeature

        raise UnsupportedFeature("input.scroll_horizontal", "no sideways wheel")

    input.backend().scroll_horizontal = no_sideways  # type: ignore[method-assign]
    answer = dc.run("desktop_scroll", {"direction": "right", "app": "firefox"}, "")
    assert "can't scroll right here" in answer


def test_drag_needs_a_yes_when_it_sounds_destructive(desk):
    _manager, _controls, _recorder = desk
    dc._spot = lambda *a, **k: (10, 20, "a file")  # type: ignore[assignment]
    try:
        answer = dc.run(
            "desktop_drag", {"source": "report.pdf", "target": "Trash", "app": "firefox"}, ""
        )
    finally:
        del dc._spot
    assert answer["action"] == "drag"
    assert "Trash" in answer["confirm"]


def test_drag_happens_without_a_yes_when_it_is_harmless(desk):
    _manager, _controls, recorder = desk
    dc._spot = lambda *a, **k: (10, 20, "a file")  # type: ignore[assignment]
    try:
        answer = dc.run(
            "desktop_drag", {"source": "icon", "target": "folder", "app": "firefox"}, ""
        )
    finally:
        del dc._spot
    assert answer == "Dragged “icon” onto “folder” in Settings — Firefox."
    assert recorder.calls[-1] == ("drag", ((10, 20), (10, 20)), {})


def test_a_headless_box_explains_there_is_nothing_to_drive(monkeypatch):
    monkeypatch.setattr(detect, "has_display", lambda: False)
    answer = dc.run("desktop_click", {"name": "Save"}, "")
    assert "headless server" in answer and "browser tools" in answer


def test_ultron_own_window_is_never_the_target(desk):
    assert dc._front().id == "0x1"
    assert dc._find_hwnd("ultron", "ultron") is None


def test_find_hwnd_prefers_the_app_over_a_mention(desk):
    manager, *_ = desk
    manager.windows[:] = [
        Window(id="0x2", title="calculator - Search", app="firefox"),
        Window(id="0x3", title="Calculator", app="gnome-calculator"),
    ]
    assert dc._find_hwnd("calculator", "gnome-calculator") == "0x3"
    assert dc._find_hwnd("calculator", "gnome-calculator", min_rank=3) == "0x3"
    assert dc._find_hwnd("nothing", "nothing") is None


def test_switch_to_tab_raises_the_browser_window(desk):
    manager, *_ = desk
    manager.windows[:] = [Window(id="0x1", title="GitHub · Where software is built", app="firefox")]
    assert dc.switch_to_tab("github.com") is True
    assert manager.focused == ["0x1"]
    assert dc.switch_to_tab("g") is False


def test_focus_resolves_an_app_name_or_a_window_id(desk):
    manager, *_ = desk
    assert dc.focus("firefox") is True
    assert dc.focus("0x1") is True
    assert manager.focused == ["0x1", "0x1"]
    assert dc.focus("nothing-like-this") is False


def test_shown_name_reads_back_the_last_listing(desk):
    dc.run("desktop_elements", {"app": "firefox"}, "")
    assert dc.shown_name("firefox", 1) == "Search settings"
    assert dc.shown_name("firefox", 99) == ""


def test_the_tools_layer_asks_for_a_window_that_is_open(desk):
    answer = dc.run("desktop_click", {"name": "Save", "app": "spotify"}, "")
    assert "Is it open?" in answer


def test_unknown_tool_and_action_say_so(desk):
    assert dc.run("desktop_teleport", {}, "") == "Unknown desktop tool desktop_teleport"
    assert dc.execute("teleport", {}) == "Unknown desktop action teleport"
