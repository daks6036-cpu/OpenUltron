"""XDG and macOS directory layout."""

from __future__ import annotations

from ultron_unix import paths


def test_xdg_overrides_are_honoured(linux, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    paths.clear_cache()
    assert paths.config_dir() == tmp_path / "cfg" / "ultron"


def test_macos_uses_library_paths(desktop_env, tmp_path):
    desktop_env(session="quartz", desktop="aqua", os_name="darwin")
    paths.clear_cache()
    assert paths.config_dir() == tmp_path / "home" / "Library" / "Application Support" / "ultron"
    assert paths.cache_dir() == tmp_path / "home" / "Library" / "Caches" / "ultron"
    assert paths.launch_agents_dir() == tmp_path / "home" / "Library" / "LaunchAgents"


def test_linux_uses_xdg_defaults(desktop_env, tmp_path):
    desktop_env()
    paths.clear_cache()
    assert paths.config_dir() == tmp_path / "config" / "ultron"
    assert paths.autostart_dir() == tmp_path / "config" / "autostart"
    assert paths.systemd_user_dir() == tmp_path / "config" / "systemd" / "user"


def test_applications_dirs_prefers_user_installs(desktop_env, tmp_path):
    desktop_env()
    dirs = paths.applications_dirs()
    assert dirs[0] == tmp_path / "home" / ".local" / "share" / "applications"
    assert dirs[-1].name == "applications"
    assert len(dirs) == len(set(dirs))


def test_ensure_creates_private_directory(tmp_path):
    target = tmp_path / "deep" / "dir"
    assert paths.ensure(target) == target
    assert target.is_dir()
    assert (target.stat().st_mode & 0o777) == 0o700
