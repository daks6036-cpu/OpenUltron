"""Server settings: precedence, derived facts and the hardened refusals."""

from __future__ import annotations

import os
import stat

import pytest

from ultron_unix.host import settings as cfg
from ultron_unix.host.secrets import generate_api_key


@pytest.fixture
def key_file(tmp_path):
    path = tmp_path / "api-key"
    path.write_text(generate_api_key(), encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def _settings(**kwargs):
    base = dict(api_key=generate_api_key(), api_key_file=None, frontend_dir=None)
    base.update(kwargs)
    return cfg.ServerSettings(**base)


def test_defaults_are_loopback_and_unexposed():
    settings = cfg.ServerSettings()
    assert (settings.host, settings.port) == (cfg.DEFAULT_HOST, cfg.DEFAULT_PORT)
    assert settings.exposed is False
    assert settings.tls_enabled is False
    assert settings.base_url == f"http://{cfg.DEFAULT_HOST}:{cfg.DEFAULT_PORT}"


def test_exposed_without_key_is_refused():
    settings = _settings(host="0.0.0.0", api_key="")
    assert settings.errors(), "wildcard bind without a key must be an error"
    with pytest.raises(cfg.ConfigError):
        settings.require_valid()


def test_exposed_with_key_but_no_tls_or_proxy_is_refused():
    settings = _settings(host="0.0.0.0")
    messages = " ".join(settings.errors())
    assert "plaintext" in messages


def test_exposed_with_key_and_proxy_is_allowed():
    settings = _settings(host="0.0.0.0", trust_proxy=True)
    assert settings.errors() == []
    assert settings.scheme == "https"


def test_exposed_with_key_and_tls_files_is_allowed(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_text("cert", encoding="utf-8")
    key.write_text("key", encoding="utf-8")
    settings = _settings(host="0.0.0.0", tls_cert=cert, tls_key=key)
    assert settings.errors() == []
    assert settings.base_url.endswith(":8000")


def test_tls_pair_must_be_complete(tmp_path):
    cert = tmp_path / "cert.pem"
    cert.write_text("cert", encoding="utf-8")
    assert any("together" in message for message in _settings(tls_cert=cert).errors())


def test_missing_tls_file_is_an_error(tmp_path):
    missing = tmp_path / "absent.pem"
    settings = _settings(host="127.0.0.1", tls_cert=missing, tls_key=missing)
    assert any("does not exist" in message for message in settings.errors())


def test_allow_insecure_opt_out():
    settings = _settings(host="0.0.0.0", trust_proxy=False, allow_insecure=True)
    assert settings.errors() == []


@pytest.mark.parametrize(
    ("overrides", "text"),
    [
        ({"port": 70000}, "outside 1-65535"),
        ({"workers": 99}, "outside 1-16"),
        ({"log_level": "shout"}, "log level"),
        ({"rate_limit_rps": 0}, "rate_limit_rps"),
        ({"max_body_mb": 0}, "max_body_mb"),
        ({"allowed_origins": ("*",)}, "wildcard CORS"),
    ],
)
def test_invalid_values_are_reported(overrides, text):
    messages = " ".join(_settings(**overrides).errors())
    assert text in messages


def test_short_key_is_a_warning_not_an_error():
    settings = _settings(api_key="short")
    assert settings.errors() == []
    assert any("characters" in message for message in settings.warnings())


def test_redacted_never_contains_the_key():
    key = generate_api_key()
    payload = _settings(host="0.0.0.0", trust_proxy=True, api_key=key).redacted()
    assert key not in str(payload)
    assert payload["api_key"].startswith("sha256:")
    assert payload["tls"] == "proxy"


def test_environment_overrides_defaults(monkeypatch):
    monkeypatch.setenv("ULTRON_SERVER_PORT", "9443")
    monkeypatch.setenv("ULTRON_SERVER_HOST", "0.0.0.0")
    monkeypatch.setenv("ULTRON_SERVER_TRUST_PROXY", "1")
    monkeypatch.setenv("ULTRON_SERVER_API_KEY", generate_api_key())
    monkeypatch.setenv("ULTRON_SERVER_RATE_LIMIT_RPS", "5.5")
    monkeypatch.setenv("ULTRON_SERVER_ALLOWED_ORIGINS", "https://a.example,https://b.example")
    settings = cfg.load_settings(config_file="/nonexistent/server.toml")
    assert (settings.host, settings.port) == ("0.0.0.0", 9443)
    assert settings.trust_proxy is True
    assert settings.rate_limit_rps == 5.5
    assert settings.allowed_origins == ("https://a.example", "https://b.example")


def test_config_file_is_used_and_overridden_by_environment(tmp_path, monkeypatch):
    path = tmp_path / "server.toml"
    path.write_text(
        '[server]\nhost = "10.0.0.5"\nport = 9000\nrate_limit_rps = 10\n', encoding="utf-8"
    )
    monkeypatch.setenv("ULTRON_SERVER_PORT", "9100")
    monkeypatch.setenv("ULTRON_SERVER_API_KEY", generate_api_key())
    settings = cfg.load_settings(config_file=path)
    assert settings.host == "10.0.0.5"
    assert settings.port == 9100
    assert settings.rate_limit_rps == 10.0
    assert settings.config_file == path


def test_broken_config_file_reports_itself(tmp_path):
    path = tmp_path / "server.toml"
    path.write_text("[server\nhost = 1", encoding="utf-8")
    with pytest.raises(cfg.ConfigError):
        cfg.load_settings(config_file=path)


def test_write_config_round_trips(tmp_path, key_file):
    settings = cfg.ServerSettings(
        host="0.0.0.0",
        port=8443,
        api_key=key_file.read_text().strip(),
        api_key_file=key_file,
        trust_proxy=True,
        allowed_origins=("https://ultron.example",),
        state_dir=tmp_path / "state",
    )
    target = cfg.write_config(settings, path=tmp_path / "server.toml")
    body = target.read_text(encoding="utf-8")
    assert "[server]" in body and 'host = "0.0.0.0"' in body
    assert "api_key" not in body.replace("api-key", "")

    reloaded = cfg.load_settings(config_file=target)
    assert (reloaded.host, reloaded.port) == ("0.0.0.0", 8443)
    assert reloaded.trust_proxy is True
    assert reloaded.allowed_origins == ("https://ultron.example",)


def test_loopback_key_file_is_read_and_permission_checked(monkeypatch, tmp_path):
    path = tmp_path / "api-key"
    path.write_text(generate_api_key(), encoding="utf-8")
    os.chmod(path, 0o644)
    monkeypatch.setenv("ULTRON_SERVER_API_KEY_FILE", str(path))
    with pytest.raises(Exception) as error:
        cfg.load_settings(config_file=tmp_path / "none.toml")
    assert "chmod 600" in str(error.value)


def test_initialise_writes_key_and_config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from ultron_unix import paths

    paths.clear_cache()
    config_file, material = cfg.initialise(host="0.0.0.0", port=9443)
    assert config_file.is_file()
    assert material.path.is_file()
    assert stat.S_IMODE(material.path.stat().st_mode) == 0o600
    assert material.key.startswith("ultron_")
    paths.clear_cache()
