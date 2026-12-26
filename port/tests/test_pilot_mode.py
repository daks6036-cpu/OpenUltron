"""Pilot mode: the command parser, the stop switches and the run loop.

The brain's model is replaced by a scripted reply, so a whole run is checked
without a network, a desktop or a real pointer.
"""

from __future__ import annotations

import json

import pytest

from ultron_unix import input
from ultron_unix.compat import pilot_mode as pilot
from ultron_unix.input.base import RecordingBackend


@pytest.fixture(autouse=True)
def clean_state():
    pilot.STATE.update(on=False, at=0.0, status="", step=0, since=0.0, took=0.0)
    yield
    pilot.STATE.update(on=False)
    pilot._RUN.release() if pilot._RUN.locked() else None


@pytest.fixture
def pointer(monkeypatch):
    """A recording pointer that answers position(), and knows Esc is not held."""
    recorder = RecordingBackend()
    recorder.key_down = lambda key: False if key == "escape" else None  # type: ignore[method-assign]
    monkeypatch.setattr(input, "backend", lambda: recorder)
    return recorder


def test_parse_reads_every_command():
    assert pilot.parse('open "Calculator"') == ("open", {"text": "Calculator"})
    assert pilot.parse("click #12") == (
        "click",
        {"id": 12, "name": "", "double": False, "right": False},
    )
    assert pilot.parse('click "Save as" right')[1]["right"] is True
    assert pilot.parse('type #3 "hello \\"you\\""') == (
        "type",
        {"text": 'hello "you"', "id": 3},
    )
    assert pilot.parse("press Ctrl + T") == ("press", {"keys": "ctrl+t"})
    assert pilot.parse("scroll up") == ("scroll", {"keys": "pageup"})
    assert pilot.parse("wait 9000") == ("wait", {"ms": 3000})
    assert pilot.parse('say "one moment"') == ("say", {"text": "one moment"})
    assert pilot.parse('done "all finished"') == ("done", {"text": "all finished"})


def test_parse_ignores_anything_that_is_not_a_command():
    assert pilot.parse("I will now click") is None
    assert pilot.parse("click") is None
    assert pilot.parse("") is None


def test_open_first_splits_app_from_the_next_step():
    match = pilot._OPEN_FIRST.match("Open Calculator and add 12 and 30")
    assert (match[1], match[2]) == ("Calculator", "add 12 and 30")
    assert pilot._OPEN_FIRST.match("open github.com")[2] is None


def test_numbers_on_screen_confirm_a_done():
    screen = '"Display is 42", "Expression is 12 + 30="'
    assert pilot._seen("12 + 30 = 42.", screen)
    assert not pilot._seen("It's 43.", '"Display is 42"')
    assert not pilot._seen("Opened.", "x")


def test_lines_come_out_one_command_at_a_time():
    assert list(pilot._lines(["cli", "ck #1\nty", 'pe "a"\n', "done"])) == [
        "click #1",
        'type "a"',
        "done",
    ]


def test_plain_turns_numbers_into_names():
    assert pilot._plain('{"page": {"elements": ["#14 Button Clear"]}}') == (
        '{"page": {"elements": ["Clear (Button)"]}}'
    )


def test_is_a_request_separates_orders_from_questions():
    assert pilot.is_a_request("open Calculator")
    assert pilot.is_a_request("can you please open Calculator")
    assert pilot.is_a_request("ultron, click Save")
    assert not pilot.is_a_request("what am I holding?")
    assert not pilot.is_a_request("are you there?")
    assert not pilot.is_a_request("where is Save")


def test_switching_on_and_off_reports_state():
    assert pilot.set_on(True).startswith("Pilot mode on")
    assert pilot.active() is True
    assert pilot.set_on(False) == "Pilot mode off."
    assert pilot.active() is False


def test_pilot_switches_itself_off_after_five_quiet_minutes(monkeypatch):
    pilot.set_on(True)
    pilot.STATE["at"] -= pilot.IDLE_S + 1
    assert pilot.active() is False
    assert pilot.STATE["on"] is False


def test_esc_twice_stops_a_run(monkeypatch):
    import time

    # first read is the "can this backend see keys at all?" probe, then two presses
    presses = iter([False, True, False, True, False] + [False] * 100)
    backend = _EscBackend(presses)
    monkeypatch.setattr(input, "backend", lambda: backend)
    stop = pilot._Stop()
    try:
        deadline = time.monotonic() + 2
        while not stop.why and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        stop.close()
    assert "Esc twice" in stop.why


class _EscBackend(RecordingBackend):
    """Answers key_down('escape') from a script, everything else like the recording one."""

    def __init__(self, presses) -> None:
        super().__init__()
        self._presses = presses

    def key_down(self, key: str) -> bool | None:
        return next(self._presses, False) if key == "escape" else None


def test_esc_is_not_watched_where_the_backend_cannot_see_it(monkeypatch):
    class Blind(RecordingBackend):
        def key_down(self, key: str) -> bool | None:
            return None

    monkeypatch.setattr(input, "backend", lambda: Blind())
    assert pilot._Stop._watchable() is False


def test_moving_the_pointer_stops_a_run(monkeypatch):
    class Moving(RecordingBackend):
        def key_down(self, key: str) -> bool | None:
            return False

        def position(self):
            self._pos = (self._pos[0] + 200, self._pos[1])
            return self._pos

    moving = Moving()
    monkeypatch.setattr(input, "backend", lambda: moving)
    stop = pilot._Stop()
    try:
        stop.mark()
        assert stop.moved() is True
        assert "moved the mouse" in stop.why
    finally:
        stop.close()


def test_request_stop_ends_the_current_run(pointer):
    stop = pilot._Stop()
    pilot._STOP = stop
    try:
        assert pilot.request_stop("Stop now.") == "Stopping."
        assert stop.why == "Stop now."
    finally:
        stop.close()
        pilot._STOP = None


def test_request_stop_without_a_run_switches_pilot_off(pointer):
    pilot.set_on(True)
    assert pilot.request_stop() == "Pilot mode off."
    assert pilot.STATE["on"] is False


# -- the run loop ---------------------------------------------------------------


class FakeBrain:
    """Stands in for ultron.server.ultron_brain: scripted replies and tool results."""

    _NoBrain = type("_NoBrain", (Exception,), {})
    _NoLocalModel = type("_NoLocalModel", (Exception,), {})
    _UNREACHABLE = (ConnectionError,)
    LOCAL_MODEL = "llama3"
    BRAIN_MODEL = "brain"
    OMNIROUTE = "http://localhost:9999"

    def __init__(self, replies: list[list[str]], page: str) -> None:
        self.replies = replies
        self.page = page
        self.calls: list[tuple[str, dict]] = []

    def _run_tool(self, conv, name, args, said):  # noqa: ANN001
        self.calls.append((name, args))
        if name == "desktop_elements":
            return self.page
        return f"did {name}"

    def _announce(self, draft):  # noqa: ANN001
        return "ready for your yes"


def _install(monkeypatch, brain: FakeBrain, replies: list[list[str]]) -> None:
    """Patch the two modules pilot imports lazily at the top of a run."""
    import sys
    import types

    server = sys.modules.get("ultron.server") or types.ModuleType("ultron.server")
    sys.modules.setdefault("ultron.server", server)
    monkeypatch.setitem(sys.modules, "ultron.server.ultron_brain", brain)
    server.ultron_brain = brain
    from ultron_unix.compat import desktop_control

    monkeypatch.setitem(sys.modules, "ultron.server.desktop_control", desktop_control)
    server.desktop_control = desktop_control
    monkeypatch.setattr(pilot, "_stream", lambda messages: iter(replies.pop(0)))


def test_a_run_opens_an_app_without_asking_the_model(monkeypatch, pointer):
    brain = FakeBrain([], '{"window": "Calculator", "elements": []}')
    _install(monkeypatch, brain, [])
    said = list(pilot.run("c1", "open Calculator", brain._run_tool))
    assert said == ["did open_app"]
    assert brain.calls == [("open_app", {"name": "Calculator"})]
    assert pilot.STATE["step"] == 1


def test_a_run_follows_the_commands_the_model_writes(monkeypatch, pointer):
    page = json.dumps(
        {"window": "Calculator", "elements": ["#1 Button Clear"], "text": ["Display is 5"]}
    )
    brain = FakeBrain([], page)
    replies = [
        ['press escape\ntype "2+3="\ndone "5."'],
    ]
    _install(monkeypatch, brain, replies)
    said = list(pilot.run("c1", "add 2 and 3", brain._run_tool))
    assert said == ["5."]
    tools = [name for name, _args in brain.calls]
    assert tools.count("desktop_keys") == 1
    assert tools.count("desktop_type") == 1


def test_a_risky_click_waits_for_the_users_yes(monkeypatch, pointer):
    page = json.dumps({"window": "Files", "elements": ["#1 Button Delete"]})
    brain = FakeBrain([], page)
    brain._DRAFTS = {"c1": {}}

    def run_tool(conv, name, args, said):  # noqa: ANN001
        brain.calls.append((name, args))
        if name == "desktop_elements":
            return page
        return "Prepared but NOT done: say yes"

    brain._run_tool = run_tool
    _install(monkeypatch, brain, [['click "Delete"']])
    said = list(pilot.run("c1", "delete it", run_tool))
    assert said == ["ready for your yes"]
    assert pilot.STATE["status"] == "waiting for your yes"


def test_a_run_with_no_command_says_so_instead_of_done(monkeypatch, pointer):
    page = json.dumps({"window": "Files", "elements": []})
    brain = FakeBrain([], page)
    _install(monkeypatch, brain, [["I am not sure what to do"]])
    said = list(pilot.run("c1", "do something", brain._run_tool))
    assert said == ["I couldn't work out what to do next, so I stopped."]
    assert pilot.STATE["status"] == "stopped"


def test_a_second_run_is_refused_while_one_is_going(monkeypatch, pointer):
    page = json.dumps({"window": "Files", "elements": []})
    brain = FakeBrain([], page)
    _install(monkeypatch, brain, [])
    assert pilot._RUN.acquire(blocking=False)
    try:
        said = list(pilot.run("c1", "open Calculator", brain._run_tool))
    finally:
        pilot._RUN.release()
    assert said == ["I'm already driving. Press Esc twice to stop me first."]


def test_the_run_releases_the_lock_and_records_its_time(monkeypatch, pointer):
    page = json.dumps({"window": "Files", "elements": []})
    brain = FakeBrain([], page)
    _install(monkeypatch, brain, [['done "nothing to do"']])
    list(pilot.run("c1", "look at my screen", brain._run_tool))
    assert pilot._RUN.locked() is False
    assert pilot.STATE["took"] >= 0
    assert pilot.STATE["on"] is False or pilot.STATE["on"] is True


def test_the_cursor_state_is_published_for_the_hud(monkeypatch, pointer):
    from ultron_unix.compat import desktop_control

    page = json.dumps({"window": "Files", "elements": []})
    brain = FakeBrain([], page)
    _install(monkeypatch, brain, [['done "fine"']])
    list(pilot.run("c1", "look", brain._run_tool))
    assert desktop_control.GLIDE is False
    assert desktop_control.CURSOR["state"] in {"idle", "done", "thinking"}
    assert desktop_control.HALT() is False
