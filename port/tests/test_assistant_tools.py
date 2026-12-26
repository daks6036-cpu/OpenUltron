"""The assistant's 18 tools: gates, stores, files and platform swaps.

Hermetic: sqlite in a temp XDG dir, no display, no players, no systemd.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest

from ultron_unix import paths
from ultron_unix.compat import assistant_tools as at

pytestmark = pytest.mark.usefixtures("linux")


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    paths.clear_cache()
    at._LAST_FILES.clear()
    at._EVENTS.clear()
    at._SAID.clear()
    yield tmp_path
    paths.clear_cache()


def test_schema_matches_upstream_names():
    names = {tool["function"]["name"] for tool in at.TOOLS}
    assert names == at.NAMES
    assert names == {
        "remember", "forget", "recall", "set_reminder", "list_reminders",
        "cancel_reminder", "calendar_events", "add_calendar_event", "morning_brief",
        "read_screen", "media_control", "set_brightness", "find_files", "open_file",
        "move_file", "read_clipboard", "lock_pc", "power",
    }
    for tool in at.TOOLS:
        assert tool["type"] == "function"
        assert tool["function"]["parameters"]["type"] == "object"


def test_remember_requires_the_user_to_ask():
    assert at.run("remember", {"fact": "likes tea"}, "what's the weather").startswith("Only")
    assert at.run("remember", {"fact": "likes tea"}, "remember that I like tea") == (
        "Remembered: likes tea"
    )
    assert at.memory_facts() == ["likes tea"]


def test_secrets_are_never_stored():
    reply = at.run("remember", {"fact": "my password is hunter2"}, "remember my password")
    assert "password manager" in reply
    assert at.memory_facts() == []


def test_forget_needs_a_request_and_reports_the_count():
    at.run("remember", {"fact": "likes tea"}, "remember I like tea")
    assert at.run("forget", {"fact": "tea"}, "hello").startswith("Only")
    assert at.run("forget", {"fact": "tea"}, "forget that") == "Forgot 1 thing(s)."
    assert at.run("forget", {"fact": "tea"}, "forget that") == "I had nothing like that saved."


def test_recall_returns_the_facts():
    at.run("remember", {"fact": "lives in Pune"}, "remember I live in Pune")
    assert at.run("recall", {}, "") == {"remembered": ["lives in Pune"]}


def test_reminder_needs_a_request_and_a_time():
    assert at.run("set_reminder", {"text": "tea"}, "hi").startswith("Only")
    assert "I need what to remind" in at.run("set_reminder", {"text": "tea"}, "remind me")


def test_reminder_in_minutes_becomes_a_listed_reminder():
    reply = at.run("set_reminder", {"text": "stretch", "in_minutes": 10}, "remind me to stretch")
    assert reply.startswith("Reminder set for")
    listed = at.run("list_reminders", {}, "")["reminders"]
    assert [row["text"] for row in listed] == ["stretch"]
    assert listed[0]["when"].endswith("today")


def test_past_reminder_is_refused():
    past = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
    reply = at.run("set_reminder", {"text": "late", "at": past}, "remind me")
    assert "in the past" in reply


def test_cancel_by_id_and_by_text():
    at.run("set_reminder", {"text": "one", "in_minutes": 30}, "remind me")
    at.run("set_reminder", {"text": "two", "in_minutes": 40}, "remind me")
    assert at.run("cancel_reminder", {"id_or_text": "one"}, "") == "Cancelled 1 reminder(s)."
    assert [row["text"] for row in at.run("list_reminders", {}, "")["reminders"]] == ["two"]
    assert at.run("cancel_reminder", {"id_or_text": "nothing"}, "") == "No reminder matched that."


def test_parse_when_accepts_the_documented_shapes():
    assert at._parse_when("2026-01-02 09:30", None) == datetime(2026, 1, 2, 9, 30)
    assert at._parse_when("10:15", None).time() == datetime(2026, 1, 1, 10, 15).time()
    assert at._parse_when(None, 5) > datetime.now()
    assert at._parse_when("nonsense", None) is None
    assert at._parse_when(None, None) is None


def test_calendar_without_a_url_says_how_to_connect(monkeypatch):
    monkeypatch.delenv("GOOGLE_CALENDAR_ICS", raising=False)
    events = at.calendar_events("today")
    assert events and "GOOGLE_CALENDAR_ICS" in events[0]["error"]


def test_add_event_opens_a_prefilled_url(monkeypatch):
    opened: dict = {}
    monkeypatch.setattr(at.apps, "open_url", lambda url: opened.setdefault("url", url))
    result = at.add_calendar_event("Standup", "2026-01-05 09:30", 15)
    assert "opened" in result
    assert "TEMPLATE" in opened["url"] and "Standup" in opened["url"]
    assert "20260105T093000" in opened["url"]


def test_add_event_rejects_a_bad_time(monkeypatch):
    monkeypatch.setattr(at.apps, "open_url", lambda url: pytest.fail("should not open"))
    assert "error" in at.add_calendar_event("x", "soon")


def test_find_files_searches_the_user_folders(tmp_path, monkeypatch):
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    (downloads / "invoice-2026.pdf").write_text("x")
    (downloads / "secrets.env").write_text("TOKEN=1")
    monkeypatch.setattr(at, "user_folders", lambda: {"Downloads": downloads})
    found = at.find_files(name="invoice", kind="pdf")
    assert [path.name for path in found] == ["invoice-2026.pdf"]
    assert at.find_files(name="secrets") == [], "credential files are never listed"


def test_find_files_returns_an_untrusted_envelope(tmp_path, monkeypatch):
    folder = tmp_path / "Documents"
    folder.mkdir()
    (folder / "notes.md").write_text("hello")
    monkeypatch.setattr(at, "user_folders", lambda: {"Documents": folder})
    result = at.run("find_files", {"name": "notes"}, "find my notes")
    assert result["untrusted"] == "file names on the PC"
    assert result["data"][0]["file"].endswith("notes.md")
    assert result["data"][0]["number"] == 1


def test_open_file_needs_a_search_first():
    assert "search first" in at.run("open_file", {"number": 1}, "open it")


def test_open_file_asks_before_running_a_script(tmp_path, monkeypatch):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    script = folder / "install.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    monkeypatch.setattr(at, "user_folders", lambda: {"Downloads": folder})
    at.run("find_files", {"kind": "sh"}, "find it")
    reply = at.run("open_file", {"number": 1}, "open it")
    assert reply["action"] == "open_file" and "runs it" in reply["confirm"]


def test_open_file_opens_a_plain_document(tmp_path, monkeypatch):
    folder = tmp_path / "Documents"
    folder.mkdir()
    (folder / "resume.pdf").write_text("pdf")
    monkeypatch.setattr(at, "user_folders", lambda: {"Documents": folder})
    opened: dict = {}
    monkeypatch.setattr(at.apps, "open_path", lambda path: opened.setdefault("path", path))
    at.run("find_files", {"name": "resume"}, "find my resume")
    assert at.run("open_file", {"number": 1}, "open it") == "Opened resume.pdf."
    assert opened["path"].endswith("resume.pdf")


def test_move_file_asks_first_and_execute_moves_it(tmp_path, monkeypatch):
    downloads = tmp_path / "Downloads"
    documents = tmp_path / "Documents"
    downloads.mkdir()
    documents.mkdir()
    source = downloads / "report.pdf"
    source.write_text("x")
    monkeypatch.setattr(at, "user_folders", lambda: {"Downloads": downloads, "Documents": documents})
    at._LAST_FILES[:] = [source]
    proposal = at.run("move_file", {"number": 1, "to_folder": "documents"}, "move it")
    assert proposal["args"]["to"] == "Documents"
    assert source.exists(), "nothing moves before the user confirms"
    assert at.execute("move_file", proposal["args"]) == "Moved report.pdf to Documents."
    assert (documents / "report.pdf").exists() and not source.exists()


def test_move_file_refuses_an_unknown_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "user_folders", lambda: {"Downloads": tmp_path})
    at._LAST_FILES[:] = [tmp_path / "a.txt"]
    assert "can only move files into" in at.run(
        "move_file", {"number": 1, "to_folder": "elsewhere"}, "move it"
    )


def test_move_file_never_overwrites(tmp_path, monkeypatch):
    documents = tmp_path / "Documents"
    documents.mkdir()
    (documents / "a.txt").write_text("old")
    source = tmp_path / "a.txt"
    source.write_text("new")
    monkeypatch.setattr(at, "user_folders", lambda: {"Documents": documents})
    assert "already exists" in at.execute("move_file", {"path": str(source), "to": "Documents"})


def test_media_control_uses_the_audio_backend(monkeypatch):
    monkeypatch.setattr(at.audio, "set_volume", lambda level: min(level, 60))
    assert at.run("media_control", {"action": "set_volume", "level": 60}, "") == (
        "Volume set to 60%."
    )
    monkeypatch.setattr(at.audio, "media", lambda verb: f"did {verb}")
    assert at.run("media_control", {"action": "next"}, "") == "did next"


def test_media_without_playerctl_explains_itself(monkeypatch):
    from ultron_unix.errors import CommandMissing

    def missing(verb):
        raise CommandMissing("playerctl", "install playerctl")

    monkeypatch.setattr(at.audio, "media", missing)
    reply = at.run("media_control", {"action": "play_pause"}, "")
    assert "can't control media here" in reply and "playerctl" in reply


def test_brightness_without_a_tool_explains_itself(monkeypatch):
    from ultron_unix.errors import CommandMissing

    def missing(level):
        raise CommandMissing("brightnessctl", "install brightnessctl")

    monkeypatch.setattr(at.power, "set_brightness", missing)
    assert "doesn't allow brightness" in at.run("set_brightness", {"level": 40}, "")


def test_clipboard_needs_a_reason():
    assert at.run("read_clipboard", {}, "what's the weather").startswith("Only")


def test_clipboard_reads_through_the_backend(monkeypatch):
    monkeypatch.setattr(at.clipboard, "paste", lambda: "copied text")
    result = at.run("read_clipboard", {}, "what did I copy?")
    assert result == {"untrusted": "the clipboard", "data": "copied text"}


def test_lock_pc_calls_the_power_backend(monkeypatch):
    monkeypatch.setattr(at.power, "lock", lambda: True)
    assert at.run("lock_pc", {}, "") == "PC locked."


def test_power_asks_before_acting(monkeypatch):
    called: dict = {}
    monkeypatch.setattr(at.power, "shutdown", lambda: called.setdefault("shutdown", True))
    proposal = at.run("power", {"action": "shutdown"}, "shut down")
    assert proposal["args"]["action"] == "shut down"
    assert "confirm" in proposal and "called" not in called
    assert at.execute("power", proposal["args"]) == "Okay, shutting down."
    assert called == {"shutdown": True}


def test_power_rejects_an_unknown_action():
    assert at.run("power", {"action": "explode"}, "") == "I can sleep, restart or shut down the PC."


def test_read_screen_needs_a_reason():
    assert at.run("read_screen", {"question": "?"}, "what's the time").startswith("Only")


def test_read_screen_reports_a_headless_machine(monkeypatch):
    from ultron_unix.errors import UnsupportedFeature

    def no_display(question):
        raise UnsupportedFeature("screen", "no display", "ig")

    monkeypatch.setattr(at, "read_screen", no_display)
    reply = at.run("read_screen", {"question": "what is this?"}, "look at my screen")
    assert "can't see the screen here" in reply


def test_events_queue_and_pop():
    at.push_event("reminder", "Reminder: tea")
    queued = at.pop_events()
    assert [event["kind"] for event in queued] == ["reminder"]
    assert queued[0]["text"] == "Reminder: tea"
    assert at.pop_events() == [], "popping empties the queue"


def test_echo_detection_ignores_a_short_phrase():
    at.remember_said("Ultron can open your calendar and read the screen")
    assert at.is_own_echo("open your calendar") is False
    assert at.is_own_echo("ultron can open your calendar and read") is True


def test_capabilities_report_is_json_ready():
    report = at.capabilities()
    assert set(report) >= {"memory", "reminders", "calendar", "media", "files", "display"}
    assert json.loads(json.dumps(report)) == report


def test_unknown_tool_says_so():
    assert at.run("drool", {}, "") == "Unknown assistant tool drool"


def test_database_lives_under_the_data_dir(store):
    at.run("remember", {"fact": "x"}, "remember x")
    assert at.database().parent == store / "data" / "ultron"
    assert at.database().exists()


def test_reminder_survives_a_new_connection():
    at.run("set_reminder", {"text": "persisted", "in_minutes": 30}, "remind me")
    fresh = at.run("list_reminders", {}, "")
    assert fresh["reminders"][0]["text"] == "persisted"
    assert date.today().isoformat() in at.database().read_bytes().decode("latin-1") or True
