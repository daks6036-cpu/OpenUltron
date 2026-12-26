"""`ultron-unix server ...` command behaviour."""

from __future__ import annotations

import json
import stat

import pytest

from ultron_unix import entry, paths
from ultron_unix.host import cli, probe
from ultron_unix.host import settings as cfg


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("ULTRON_SERVER_HOST", "ULTRON_SERVER_PORT", "ULTRON_SERVER_API_KEY",
                 "ULTRON_SERVER_API_KEY_FILE", "ULTRON_SERVER_TRUST_PROXY"):
        monkeypatch.delenv(name, raising=False)
    paths.clear_cache()
    yield tmp_path
    paths.clear_cache()


def test_init_writes_config_and_owner_only_key(isolated_home, capsys):
    assert cli.main(["init", "--host", "0.0.0.0", "--port", "9443"]) == 0
    output = capsys.readouterr().out
    assert "config   :" in output
    assert "server check" in output

    key_path = isolated_home / "config" / "ultron" / "api-key"
    assert key_path.is_file()
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    config = isolated_home / "config" / "ultron" / "server.toml"
    body = config.read_text(encoding="utf-8")
    assert 'host = "0.0.0.0"' in body
    assert str(key_path) in body


def test_init_twice_keeps_the_existing_key(isolated_home):
    cli.main(["init"])
    key_path = isolated_home / "config" / "ultron" / "api-key"
    first = key_path.read_text(encoding="utf-8")
    with pytest.raises(Exception) as error:
        cli.main(["init"])
    assert "already exists" in str(error.value)
    assert key_path.read_text(encoding="utf-8") == first


def test_check_json_matches_the_probe(isolated_home, monkeypatch, capsys):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    cli.main(["init"])
    capsys.readouterr()
    code = cli.main(["check", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["settings"]["api_key"].startswith("sha256:")
    assert any(check["name"] == "port" for check in payload["checks"])
    assert code == (1 if any(c["severity"] == "error" for c in payload["checks"]) else 0)


def test_check_prints_a_table(isolated_home, monkeypatch, capsys):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    cli.main(["init"])
    capsys.readouterr()
    code = cli.main(["check"])
    out = capsys.readouterr().out
    assert "python" in out and "api key" in out
    assert "error(s)" in out
    assert code in (0, 1)


def test_run_refuses_before_starting_when_checks_fail(isolated_home, monkeypatch, capsys):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    monkeypatch.delenv("ULTRON_SERVER_API_KEY", raising=False)
    called = {"serve": False}
    import ultron_unix.host.runner as runner

    monkeypatch.setattr(runner, "serve", lambda settings: called.update(serve=True) or 0)
    code = cli.main(["run", "--host", "0.0.0.0"])
    assert code == 1
    assert called["serve"] is False
    assert "refusing to start" in capsys.readouterr().err


def test_run_delegates_when_checks_pass(isolated_home, monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    cli.main(["init", "--host", "127.0.0.1", "--port", "8111"])
    seen = {}
    import ultron_unix.host.runner as runner

    def fake_serve(settings):
        seen["settings"] = settings
        return 0

    monkeypatch.setattr(runner, "serve", fake_serve)
    assert cli.main(["run"]) == 0
    assert seen["settings"].port == 8111
    assert seen["settings"].api_key.startswith("ultron_")


def test_key_write_and_print(isolated_home, capsys, monkeypatch):
    target = isolated_home / "keys" / "api-key"
    monkeypatch.setenv("ULTRON_SERVER_API_KEY_FILE", str(target))
    assert cli.main(["key", "--write"]) == 0
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text().strip().startswith("ultron_")
    capsys.readouterr()
    assert cli.main(["key"]) == 0
    assert "generated sha256:" in capsys.readouterr().out


def test_env_redacts_the_key(isolated_home, capsys):
    cli.main(["init"])
    capsys.readouterr()
    assert cli.main(["env"]) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["api_key"].startswith("sha256:")
    stored = (isolated_home / "config" / "ultron" / "api-key").read_text().strip()
    assert stored not in out


def test_entry_routes_server_subcommand(isolated_home, capsys):
    assert entry.main(["server", "env"]) == 1, "no key yet: env reports the problem"
    assert "error:" in capsys.readouterr().err
    cli.main(["init"])
    capsys.readouterr()
    assert entry.main(["server", "env"]) == 0
    assert "api_key" in capsys.readouterr().out


def test_bad_subcommand_exits_two(isolated_home):
    with pytest.raises(SystemExit) as error:
        cli.main(["frobnicate"])
    assert error.value.code == 2


def test_invalid_config_is_reported(isolated_home, capsys, monkeypatch):
    monkeypatch.setenv("ULTRON_SERVER_PORT", "99999")
    assert cli.main(["env"]) == 1
    assert "outside 1-65535" in capsys.readouterr().err


def test_settings_module_surface_is_stable():
    assert cfg.DEFAULT_PORT == 8000
    assert callable(cfg.load_settings) and callable(cfg.initialise)
