"""The .desktop reader: localised names, field codes, hidden flags, precedence."""

from __future__ import annotations

from ultron_unix.apps import desktop_entries as de

SAMPLE = """[Desktop Entry]
Type=Application
Name=Code
Name[de]=Code (Deutsch)
Name[de_DE]=Code (Deutsch DE)
GenericName=Text Editor
Comment=Edit files %U
Exec=/usr/bin/code --unity %F
Icon=code
Keywords=editor;code;
Categories=Development;IDE;
StartupWMClass=Code
Terminal=false

[Desktop Action new-window]
Name=New Window
Exec=/usr/bin/code --new-window
"""


def _write(tmp_path, name: str, text: str):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_uses_locale_specific_name(tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    entry = de.parse(SAMPLE, tmp_path / "code.desktop", "code.desktop")
    assert entry is not None
    assert entry.name == "Code (Deutsch DE)"


def test_parse_falls_back_to_plain_name(tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "en_IN.UTF-8")
    entry = de.parse(SAMPLE, tmp_path / "code.desktop")
    assert entry is not None
    assert entry.name == "Code"


def test_exec_field_codes_are_dropped(tmp_path):
    entry = de.parse(SAMPLE, tmp_path / "code.desktop")
    assert entry is not None
    assert entry.command() == ["/usr/bin/code", "--unity"]


def test_actions_are_read(tmp_path):
    entry = de.parse(SAMPLE, tmp_path / "code.desktop")
    assert entry is not None
    assert [action.name for action in entry.actions] == ["New Window"]
    assert entry.actions[0].command() == ["/usr/bin/code", "--new-window"]


def test_aliases_include_generic_name_and_keywords(tmp_path):
    entry = de.parse(SAMPLE, tmp_path / "code.desktop", "code.desktop")
    assert entry is not None
    assert {"code", "text editor", "editor"} <= entry.alias_names()


def test_hidden_and_nodisplay_are_not_visible(tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    hidden = de.parse(SAMPLE.replace("Terminal=false", "Hidden=true"), tmp_path / "a.desktop")
    nodisplay = de.parse(SAMPLE.replace("Terminal=false", "NoDisplay=true"), tmp_path / "b.desktop")
    assert hidden is not None and hidden.visible("gnome") is False
    assert nodisplay is not None and nodisplay.visible("gnome") is False


def test_only_show_in_limits_the_desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    entry = de.parse(SAMPLE.replace("Terminal=false", "OnlyShowIn=GNOME;"), tmp_path / "a.desktop")
    assert entry is not None
    assert entry.visible("gnome") is True
    assert entry.visible("kde") is False


def test_missing_exec_is_not_an_application(tmp_path):
    assert de.parse("[Desktop Entry]\nType=Application\nName=Broken\n", tmp_path / "x.desktop") is None
    assert de.parse("[Desktop Entry]\nType=Link\nName=Link\n", tmp_path / "y.desktop") is None


def test_unescape_and_split_exec():
    assert de.unescape(r"a\sb") == "a b"
    assert de.unescape(r"a\\b") == r"a\b"
    assert de.split_exec('"/opt/My App/run" --flag') == ["/opt/My App/run", "--flag"]


def test_scan_earlier_directories_win(tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    high = tmp_path / "high"
    low = tmp_path / "low"
    _write(high, "app.desktop", SAMPLE)
    _write(low, "app.desktop", SAMPLE.replace("Name=Code", "Name=Shadowed"))
    found = de.scan([high, low])
    assert found["app.desktop"].name == "Code"


def test_scan_flattens_nested_flatpak_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    _write(tmp_path, "org.example.Game.desktop", SAMPLE)
    found = de.scan([tmp_path])
    assert "org.example.Game.desktop" in found
