"""App lookup and launching."""

from __future__ import annotations

from ultron_unix import apps as apps_pkg

ENTRY = """[Desktop Entry]
Type=Application
Name={name}
Exec=/usr/bin/{name_lower} %U
Keywords={keywords}
"""


def _install(tmp_path, monkeypatch, *names: tuple[str, str]):
    directory = tmp_path / "applications"
    directory.mkdir(parents=True, exist_ok=True)
    for name, keywords in names:
        (directory / f"{name.lower()}.desktop").write_text(
            ENTRY.format(name=name, name_lower=name.lower(), keywords=keywords), encoding="utf-8"
        )
    monkeypatch.setattr("ultron_unix.paths.applications_dirs", lambda: [directory])
    apps_pkg.reset()
    return directory


def test_find_prefers_whole_words_then_the_shortest_name(tmp_path, monkeypatch, desktop_env):
    desktop_env()
    _install(
        tmp_path,
        monkeypatch,
        ("CodexBar", ""),
        ("Codex", ""),
        ("Visual Studio Code", "vscode"),
    )
    assert apps_pkg.find("Codex").name == "Codex"
    assert apps_pkg.find("visual studio code").name == "Visual Studio Code"


def test_find_matches_keywords(tmp_path, monkeypatch, desktop_env):
    desktop_env()
    _install(tmp_path, monkeypatch, ("Text Editor", "editor;notepad"))
    assert apps_pkg.find("notepad").name == "Text Editor"


def test_unknown_app_is_none(tmp_path, monkeypatch, desktop_env):
    desktop_env()
    _install(tmp_path, monkeypatch, ("Firefox", ""))
    assert apps_pkg.find("Zork") is None


def test_launch_spawns_the_entry_command(tmp_path, monkeypatch, desktop_env, fake_shell):
    desktop_env()
    _install(tmp_path, monkeypatch, ("Firefox", ""))
    app = apps_pkg.find("Firefox")
    assert app is not None
    apps_pkg.launch(app)
    assert fake_shell.spawned and fake_shell.spawned[-1][0] == "/usr/bin/firefox"


def test_launch_by_name_returns_the_app(tmp_path, monkeypatch, desktop_env, fake_shell):
    desktop_env()
    _install(tmp_path, monkeypatch, ("Spotify", ""))
    assert apps_pkg.launch_by_name("spotify").name == "Spotify"
    assert apps_pkg.launch_by_name("nope") is None


def test_open_path_uses_xdg_open(monkeypatch, desktop_env, fake_shell):
    desktop_env()
    fake_shell.install(monkeypatch, replace={"xdg-open": "/usr/bin/xdg-open"})
    fake_shell.responses["xdg-open"] = ""
    assert apps_pkg.open_path("/tmp/file.txt") is True
    assert fake_shell.calls[-1] == ["xdg-open", "/tmp/file.txt"]


def test_open_url_refuses_non_web_schemes(desktop_env):
    desktop_env()
    try:
        apps_pkg.open_url("file:///etc/passwd")
    except Exception as exc:
        assert "non-web" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("file:// should be refused")


def test_macos_bundles_are_discovered(tmp_path, monkeypatch, desktop_env):
    desktop_env(session="quartz", desktop="aqua", os_name="darwin")
    bundle = tmp_path / "Applications" / "Safari.app" / "Contents"
    bundle.mkdir(parents=True)
    (bundle / "Info.plist").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleDisplayName</key><string>Safari</string>
<key>CFBundleIdentifier</key><string>com.apple.Safari</string>
</dict></plist>
""",
        encoding="utf-8",
    )
    monkeypatch.setattr("ultron_unix.paths.applications_dirs", lambda: [tmp_path / "Applications"])
    apps_pkg.reset()
    app = apps_pkg.find("safari")
    assert app is not None and app.kind == "bundle"
    assert app.command == ("open", "-a", str(bundle.parent))
