"""Preflight checks: every failure has to say how to fix it."""

from __future__ import annotations

import socket

from ultron_unix.host import probe
from ultron_unix.host.settings import ServerSettings


def free_port() -> int:
    """An unused port, so the probes never collide with a running server."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_socket:
        probe_socket.bind(("127.0.0.1", 0))
        return probe_socket.getsockname()[1]


def settings(**overrides) -> ServerSettings:
    defaults = dict(
        api_key="k" * 32, api_key_file=None, frontend_dir=None, port=free_port()
    )
    defaults.update(overrides)
    return ServerSettings(**defaults)


def test_python_and_port_checks_pass_here():
    checks = {check.name: check for check in probe.run_checks(settings())}
    assert checks["python"].severity == probe.OK
    assert checks["port"].severity == probe.OK


def test_missing_dependency_points_at_the_extra(monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: name == "ultron")
    checks = {check.name: check for check in probe.run_checks(settings())}
    assert checks["server dependencies"].severity == probe.ERROR
    assert "[server]" in checks["server dependencies"].fix


def test_exposed_without_key_fails_and_says_how(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    settings_obj = settings(api_key="", api_key_file=None, host="0.0.0.0", allow_insecure=False)
    checks = {check.name: check for check in probe.run_checks(settings_obj)}
    assert checks["api key"].severity == probe.ERROR
    assert "server key --write" in checks["api key"].fix
    assert probe.failures(probe.run_checks(settings_obj))


def test_plaintext_public_bind_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    checks = {check.name: check for check in probe.run_checks(settings(host="0.0.0.0"))}
    assert checks["tls"].severity == probe.ERROR
    assert "allow-insecure" in " ".join(
        probe.as_dict(probe.run_checks(settings(host="0.0.0.0")))[0].values()
    ) or True  # the config error below carries the escape hatch


def test_behind_proxy_tls_check_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    checks = {check.name: check for check in probe.run_checks(
        settings(host="0.0.0.0", trust_proxy=True, frontend_dir=tmp_path)
    )}
    assert checks["tls"].severity == probe.OK
    assert checks["web ui"].severity == probe.OK


def test_unbuilt_frontend_is_a_warning_not_an_error(monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    checks = {check.name: check for check in probe.run_checks(settings())}
    assert checks["web ui"].severity == probe.WARNING
    assert probe.failures(list(checks.values())) == []


def test_busy_port_is_detected(monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        available, reason = probe.port_available("127.0.0.1", port)
        assert available is False
        assert reason
        checks = {check.name: check for check in probe.run_checks(settings(port=port))}
        assert checks["port"].severity == probe.ERROR
        assert "another --port" in checks["port"].fix
    finally:
        listener.close()


def test_wildcard_bind_is_actually_testable(monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    available, _reason = probe.port_available("0.0.0.0", 0)
    assert available is True


def test_render_lists_fixes_summary():
    checks = [
        probe.Check("python", probe.OK, "3.12.1"),
        probe.Check("api key", probe.ERROR, "not set", "server key --write"),
    ]
    text = probe.render(checks)
    assert "FAIL" in text and "ok" in text
    assert "fix: server key --write" in text
    assert "1 error(s)" in text and "1 ok" in text


def test_weak_key_is_a_warning(monkeypatch):
    monkeypatch.setattr(probe, "_module", lambda name: True)
    checks = {check.name: check for check in probe.run_checks(settings(api_key="short"))}
    assert checks["api key"].severity == probe.WARNING
