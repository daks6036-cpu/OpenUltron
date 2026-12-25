"""Startup apps: XDG autostart, systemd user units and LaunchAgents."""

from __future__ import annotations

import plistlib

import pytest

from ultron_unix import paths, startup

AUTOSTART = """[Desktop Entry]
Type=Application
Name={name}
Exec={exec_line}
"""


def _autostart(paths_list, name: str, exec_line: str = "/usr/bin/app") -> None:
    for directory in paths_list:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{name.lower().replace(' ', '-')}.desktop").write_text(
            AUTOSTART.format(name=name, exec_line=exec_line), encoding="utf-8"
        )


def test_xdg_entries_are_listed_and_user_overrides_system(desktop_env, monkeypatch, tmp_path):
    desktop_env()
    system_dir = tmp_path / "system-autostart"
    user_dir = paths.autostart_dir()
    monkeypatch.setattr(paths, "system_autostart_dirs", lambda: [system_dir])
    _autostart([system_dir], "Dropbox")
    _autostart([user_dir], "Dropbox", "/usr/bin/dropbox --hidden")

    entries = {entry.name: entry for entry in startup.xdg_entries()}
    assert entries["Dropbox"].scope == startup.USER
    assert entries["Dropbox"].command == "/usr/bin/dropbox --hidden"
    assert entries["Dropbox"].enabled is True


def test_disabling_a_system_entry_writes_a_user_override(desktop_env, monkeypatch, tmp_path):
    desktop_env()
    system_dir = tmp_path / "system-autostart"
    monkeypatch.setattr(paths, "system_autostart_dirs", lambda: [system_dir])
    _autostart([system_dir], "Dropbox")

    ok, message = startup.set_enabled("dropbox", False)

    assert ok is True and "no longer" in message
    override = paths.autostart_dir() / "dropbox.desktop"
    assert override.exists()
    assert "Hidden=true" in override.read_text(encoding="utf-8")
    # /etc was never written to.
    assert "Hidden" not in (system_dir / "dropbox.desktop").read_text(encoding="utf-8")


def test_reenabling_clears_the_hidden_flag(desktop_env, monkeypatch, tmp_path):
    desktop_env()
    monkeypatch.setattr(paths, "system_autostart_dirs", lambda: [])
    _autostart([paths.autostart_dir()], "Spotify")

    startup.set_enabled("spotify", False)
    assert "Hidden=true" in (paths.autostart_dir() / "spotify.desktop").read_text(encoding="utf-8")

    startup.set_enabled("spotify", True)
    body = (paths.autostart_dir() / "spotify.desktop").read_text(encoding="utf-8")
    assert "Hidden=false" in body and "Name=Spotify" in body


def test_systemd_units_report_enabled_state(desktop_env, monkeypatch, fake_shell):
    desktop_env()
    unit_dir = paths.systemd_user_dir()
    unit_dir.mkdir(parents=True)
    (unit_dir / "ultron.service").write_text(
        "[Unit]\nDescription=Ultron\n[Service]\nExecStart=/usr/bin/ultron serve\n[Install]\nWantedBy=default.target\n",
        encoding="utf-8",
    )
    fake_shell.install(monkeypatch, replace={"systemctl": "/usr/bin/systemctl"})
    fake_shell.responses["systemctl"] = "enabled\n"

    entries = startup.systemd_entries()

    assert [entry.name for entry in entries] == ["ultron"]
    assert entries[0].enabled is True
    assert entries[0].command == "/usr/bin/ultron serve"


def test_disabling_a_systemd_unit_calls_systemctl(desktop_env, monkeypatch, fake_shell):
    desktop_env()
    unit_dir = paths.systemd_user_dir()
    unit_dir.mkdir(parents=True)
    (unit_dir / "ultron.service").write_text("[Service]\nExecStart=/bin/true\n", encoding="utf-8")
    fake_shell.install(monkeypatch, replace={"systemctl": "/usr/bin/systemctl"})
    fake_shell.responses["systemctl"] = ""

    ok, _ = startup.set_enabled("ultron", False)

    assert ok is True
    assert ["systemctl", "--user", "disable", "ultron"] in fake_shell.calls


@pytest.fixture
def mac(desktop_env, desktop="aqua"):
    desktop_env(session="quartz", desktop="aqua", os_name="darwin")


def _agent(directory, label: str = "com.example.thing", disabled: bool = False):
    directory.mkdir(parents=True, exist_ok=True)
    data = {"Label": label, "ProgramArguments": ["/usr/local/bin/thing", "--run"]}
    if disabled:
        data["Disabled"] = True
    path = directory / f"{label}.plist"
    with path.open("wb") as handle:
        plistlib.dump(data, handle)
    return path


def test_launch_agents_are_listed(mac, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "launch_agents_system_dir", lambda: tmp_path / "system-agents")
    _agent(paths.launch_agents_dir())
    _agent(tmp_path / "system-agents", "com.example.other")

    entries = {entry.name: entry for entry in startup.entries()}

    assert set(entries) == {"com.example.thing", "com.example.other"}
    assert entries["com.example.thing"].command == "/usr/local/bin/thing --run"
    assert entries["com.example.thing"].enabled is True


def test_disabling_a_launch_agent_sets_disabled(mac, monkeypatch, tmp_path, fake_shell):
    monkeypatch.setattr(paths, "launch_agents_system_dir", lambda: tmp_path / "none")
    path = _agent(paths.launch_agents_dir())
    fake_shell.install(monkeypatch, replace={"launchctl": "/bin/launchctl"})
    fake_shell.responses["launchctl"] = ""

    ok, _ = startup.set_enabled("com.example.thing", False)

    assert ok is True
    with path.open("rb") as handle:
        data = plistlib.load(handle)
    assert data["Disabled"] is True
    assert any(call[:2] == ["launchctl", "bootout"] for call in fake_shell.calls)


def test_unknown_startup_name_reports_cleanly(desktop_env, monkeypatch):
    desktop_env()
    monkeypatch.setattr(paths, "system_autostart_dirs", lambda: [])
    ok, message = startup.set_enabled("nothing-here", True)
    assert ok is False
    assert "No startup app matches" in message
