"""The ported pc_control tools behave like the Windows originals."""

from __future__ import annotations

from pathlib import Path

import pytest

from ultron_unix import startup
from ultron_unix.compat import pc_control as pc


def test_tool_schemas_are_well_formed():
    names = [tool["function"]["name"] for tool in pc.TOOLS]
    assert names == [
        "open_app",
        "open_website",
        "system_status",
        "close_app",
        "clean_temp_files",
        "startup_apps",
        "set_startup_app",
    ]
    assert pc.NAMES == set(names)
    for tool in pc.TOOLS:
        assert tool["type"] == "function"
        assert tool["function"]["parameters"]["type"] == "object"


def test_unknown_tool_reports_itself():
    assert pc.run("teleport", {}, "") == "Unknown PC tool teleport"


def test_open_app_raises_an_open_window_instead_of_a_second_copy(monkeypatch, desktop_env):
    desktop_env()
    focused = []
    monkeypatch.setattr(pc, "_running", lambda app: "0xabc")
    monkeypatch.setattr("ultron_unix.windows.find", lambda app="", title="": object())
    monkeypatch.setattr("ultron_unix.windows.focus", lambda window: focused.append(window) or True)

    out = pc.run("open_app", {"name": "the Firefox browser"}, "open firefox")

    assert out == "the Firefox browser was already open; I brought it to the front."
    assert focused


def test_open_app_launches_an_installed_app(monkeypatch, desktop_env):
    desktop_env()
    launched = []

    class FakeApp:
        name = "Firefox"
        path = Path("/usr/share/applications/firefox.desktop")

        def launch(self) -> None:
            launched.append(self.name)

    monkeypatch.setattr(pc, "_running", lambda app: None)
    monkeypatch.setattr("ultron_unix.apps.find", lambda name: FakeApp())

    assert pc.run("open_app", {"name": "Firefox"}, "open firefox") == "Opened Firefox."
    assert launched == ["Firefox"]


def test_open_app_says_plainly_when_it_cannot_find_one(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr(pc, "_running", lambda app: None)
    monkeypatch.setattr("ultron_unix.apps.find", lambda name: None)

    out = pc.run("open_app", {"name": "Zork"}, "open zork")

    assert out.startswith("I couldn't find an app called Zork")
    assert "Start Menu" not in out


def test_open_website_searches_google_for_plain_words(monkeypatch, desktop_env):
    desktop_env()
    opened = []
    monkeypatch.setattr("ultron_unix.apps.open_url", lambda url: opened.append(url) or True)

    assert pc.run("open_website", {"url_or_search": "weather in pune"}, "") == (
        "Searching Google for weather in pune."
    )
    assert opened == ["https://www.google.com/search?q=weather+in+pune"]


def test_open_website_opens_a_site_the_user_named(monkeypatch, desktop_env):
    desktop_env()
    opened = []
    monkeypatch.setattr("ultron_unix.apps.open_url", lambda url: opened.append(url) or True)
    monkeypatch.setattr("ultron_unix.windows.switch_to_tab", lambda site: False)
    monkeypatch.setattr(pc, "_showing", lambda site: False)
    pc._OPENED.clear()

    assert pc.run("open_website", {"url_or_search": "github.com"}, "open github") == "Opened github.com."
    assert opened == ["https://github.com"]


def test_open_website_switches_to_an_existing_tab(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr("ultron_unix.windows.switch_to_tab", lambda site: True)

    out = pc.run("open_website", {"url_or_search": "github.com"}, "open github")

    assert out == "github.com was already open; I switched to its tab."


def test_open_website_does_not_duplicate_a_recently_opened_site(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr("ultron_unix.windows.switch_to_tab", lambda site: False)
    monkeypatch.setattr("ultron_unix.apps.open_url", lambda url: True)
    pc._OPENED.clear()
    pc.run("open_website", {"url_or_search": "github.com"}, "open github")

    out = pc.run("open_website", {"url_or_search": "github.com"}, "open github")

    assert "already open in the user's browser" in out
    pc._OPENED.clear()


def test_open_website_asks_before_opening_a_site_the_model_invented(desktop_env, monkeypatch):
    desktop_env()
    monkeypatch.setattr("ultron_unix.windows.switch_to_tab", lambda site: False)
    monkeypatch.setattr(pc, "_showing", lambda site: False)

    out = pc.run("open_website", {"url_or_search": "evil.example/steal?x=1"}, "open my mail")

    assert out["action"] == "open_url"
    assert out["args"] == {"url": "https://evil.example/steal?x=1"}
    assert "Say yes" in out["confirm"]


def test_open_website_rejects_non_web_urls(desktop_env):
    desktop_env()
    assert pc.run("open_website", {"url_or_search": "ftp://x.example"}, "") == (
        "That isn't a web address I can open."
    )


def test_system_status_has_the_upstream_shape(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr(
        "ultron_unix.proc.system_status",
        lambda top=6: {
            "cpu_pct": 12.5,
            "ram_used_pct": 40.0,
            "ram_free_gb": 8.0,
            "disk_free_gb": 100.0,
            "disk_used_pct": 50.0,
            "top_apps_by_memory": [{"app": "firefox", "ram_mb": 900}],
            "session": "x11",
            "idle_seconds": 3,
        },
    )

    out = pc.run("system_status", {}, "")

    assert out == {
        "cpu_pct": 12.5,
        "ram_used_pct": 40.0,
        "ram_free_gb": 8.0,
        "disk_free_gb": 100.0,
        "disk_used_pct": 50.0,
        "top_apps_by_memory": [{"app": "firefox", "ram_mb": 900}],
    }


def test_close_app_only_prepares_the_action(monkeypatch, desktop_env):
    desktop_env()

    class FakeProc:
        info = {"name": "code", "username": "me"}

    monkeypatch.setattr(pc, "_match_processes", lambda name: [FakeProc()])

    out = pc.run("close_app", {"name": "VS Code"}, "")

    assert out["action"] == "close_app"
    assert "I'm about to close code" in out["confirm"]
    assert "Unsaved work" in out["confirm"]


def test_execute_closes_after_approval(monkeypatch, desktop_env):
    desktop_env()

    class FakeProc:
        info = {"name": "code", "username": "me"}

    monkeypatch.setattr(pc, "_match_processes", lambda name: [FakeProc()])
    monkeypatch.setattr("ultron_unix.proc.terminate", lambda procs, timeout=5: [])

    assert pc.execute("close_app", {"name": "code"}) == "Closed code."


def test_close_app_refuses_protected_processes(desktop_env):
    desktop_env()
    assert "isn't running (or it's a protected system app" in pc.run("close_app", {"name": "python"}, "")


def test_clean_temp_files_measures_before_asking(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr("ultron_unix.cleanup.measure", lambda older_than_hours=24: (50 * 2**20, 120))

    out = pc.run("clean_temp_files", {}, "")

    assert out["action"] == "clean_temp"
    assert "120 temp files" in out["confirm"]
    assert "50 MB" in out["confirm"]


def test_clean_temp_files_when_there_is_nothing_to_do(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr("ultron_unix.cleanup.measure", lambda older_than_hours=24: (0, 0))
    assert pc.run("clean_temp_files", {}, "") == "There are no old temp files to clean."


def test_execute_clean_temp_reports_what_was_freed(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr("ultron_unix.cleanup.clean", lambda older_than_hours=24: (10 * 2**20, 7))
    assert pc.execute("clean_temp", {}) == (
        "Done. Deleted 7 temp files and freed about 10 MB. Files in use were skipped."
    )


def _entry(name="Dropbox", scope=startup.USER, kind=startup.XDG, enabled=True):
    return startup.StartupEntry(
        name=name, enabled=enabled, scope=scope, kind=kind, path=Path("/tmp/x.desktop")
    )


def test_startup_apps_lists_entries(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr("ultron_unix.startup.entries", lambda: [_entry(), _entry("steam", enabled=False)])

    out = pc.run("startup_apps", {}, "")

    assert out == {
        "startup_apps": [
            {"name": "Dropbox", "enabled": True, "scope": "USER", "kind": "xdg"},
            {"name": "steam", "enabled": False, "scope": "USER", "kind": "xdg"},
        ]
    }


def test_set_startup_app_asks_for_confirmation(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr("ultron_unix.startup.entries", lambda: [_entry()])

    out = pc.run("set_startup_app", {"name": "dropbox", "enabled": False}, "")

    assert out["action"] == "set_startup"
    assert "disable Dropbox" in out["confirm"]


def test_execute_set_startup_delegates_to_startup_module(monkeypatch, desktop_env):
    desktop_env()
    monkeypatch.setattr(
        "ultron_unix.startup.set_enabled", lambda name, enabled: (True, f"{name} will {'now' if enabled else 'no longer'} start.")
    )

    assert pc.execute("set_startup", {"name": "Dropbox", "enabled": True}) == "Dropbox will now start."


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("the Edge browser", "edge"), ("Calculator app", "calculator"), ("Spotify", "spotify")],
)
def test_app_names_are_cleaned(raw, expected):
    assert pc._clean_target(raw) == expected


def test_shortcuts_map_names_to_install_paths(desktop_env, monkeypatch):
    desktop_env()

    class FakeApp:
        name = "Firefox"
        path = Path("/usr/share/applications/firefox.desktop")
        aliases = ("firefox", "web browser")

    monkeypatch.setattr("ultron_unix.apps.list_apps", lambda: [FakeApp()])
    shortcuts = pc._start_menu_shortcuts()
    assert shortcuts["firefox"] == Path("/usr/share/applications/firefox.desktop")
    assert shortcuts["web browser"] == Path("/usr/share/applications/firefox.desktop")
