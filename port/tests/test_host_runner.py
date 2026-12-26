"""Handing over to upstream: uvicorn options, the patched runner, process bits."""

from __future__ import annotations

import os
import sys
import types

import pytest

from ultron_unix.host import hardening, runner
from ultron_unix.host.settings import ServerSettings

pytest.importorskip("uvicorn")


def settings(**overrides) -> ServerSettings:
    defaults = dict(api_key="k" * 32, api_key_file=None, frontend_dir=None)
    defaults.update(overrides)
    return ServerSettings(**defaults)


def test_plain_http_options_ignore_forwarded_headers():
    options = runner.uvicorn_kwargs(settings())
    assert options["host"] == "127.0.0.1"
    assert options["port"] == 8000
    assert options["proxy_headers"] is False
    assert options["forwarded_allow_ips"] == ""
    assert options["access_log"] is False
    assert options["server_header"] is False
    assert options["timeout_graceful_shutdown"] == 20


def test_uvicorn_never_rewrites_the_client_itself():
    # The port resolves forwarded headers in its own middleware, because uvicorn's
    # proxy_headers would erase the socket peer before trust could be decided.
    options = runner.uvicorn_kwargs(
        settings(host="0.0.0.0", trust_proxy=True, trusted_proxies=("127.0.0.1", "::1"))
    )
    assert options["proxy_headers"] is False
    assert options["forwarded_allow_ips"] == ""


def test_tls_files_are_passed_through(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_text("c")
    key.write_text("k")
    options = runner.uvicorn_kwargs(settings(tls_cert=cert, tls_key=key))
    assert options["ssl_certfile"] == str(cert)
    assert options["ssl_keyfile"] == str(key)
    assert options["ssl_version"] == 17


def test_banner_shows_fingerprint_not_key():
    key = "k" * 32
    text = runner.banner(settings(host="0.0.0.0", trust_proxy=True))
    assert runner.banner(settings()).count("127.0.0.1:8000") == 1
    assert key not in text
    assert "sha256:" in text
    assert "TLS at proxy" in text
    assert "0.0.0.0:8000" in text


def test_prepare_environment_wires_the_upstream_variable(monkeypatch):
    monkeypatch.delenv("OPENJARVIS_API_KEY", raising=False)
    key = "k" * 32
    runner.prepare_environment(settings(api_key=key))
    assert os.environ["OPENJARVIS_API_KEY"] == key
    assert os.environ["ULTRON_UNIX_SERVER"] == "1"


def test_pid_file_round_trip(tmp_path):
    path = tmp_path / "run" / "server.pid"
    runner.write_pid(path)
    assert path.read_text().strip() == str(os.getpid())
    runner.clear_pid(path)
    assert not path.exists()
    runner.clear_pid(path)  # idempotent


def fake_upstream(monkeypatch, captured):
    """A minimal stand-in for the three upstream modules the port patches.

    Keeps these tests independent of whether the full Ultron dependency tree is
    installed, while still exercising the real wrapping code paths.
    """
    ultron = types.ModuleType("ultron")
    ultron.__path__ = []
    server = types.ModuleType("ultron.server")
    server.__path__ = []
    app_module = types.ModuleType("ultron.server.app")
    daemon = types.ModuleType("ultron.server.daemon")
    cli_package = types.ModuleType("ultron.cli")
    cli_package.__path__ = []
    cli_module = types.ModuleType("ultron.cli.cli")

    def original_create_app(*args, **kwargs):
        captured["create_app_kwargs"] = kwargs
        from fastapi import FastAPI

        return FastAPI()

    class FakeServer:
        def __init__(self, config):
            captured["config"] = config

        def run(self):
            captured["ran"] = True

    def original_run_server(app, *, host, port, log_level="info"):
        captured["upstream_run"] = (host, port, log_level)

    def fake_cli_main(args, standalone_mode=True, prog_name=None):
        captured["cli_args"] = args
        captured["cli_env"] = os.environ.get("OPENJARVIS_API_KEY")

    app_module.create_app = original_create_app
    daemon.run_server = original_run_server
    daemon.DaemonServer = FakeServer
    cli_module.main = fake_cli_main
    server.app = app_module
    server.daemon = daemon
    cli_package.cli = cli_module
    ultron.server = server
    ultron.cli = cli_package
    for name, module in {
        "ultron": ultron,
        "ultron.server": server,
        "ultron.server.app": app_module,
        "ultron.server.daemon": daemon,
        "ultron.cli": cli_package,
        "ultron.cli.cli": cli_module,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    return app_module, daemon, cli_module


def test_patched_runner_swaps_in_configured_uvicorn(monkeypatch):
    captured: dict = {}
    _app, daemon_module, _cli = fake_upstream(monkeypatch, captured)
    original = daemon_module.run_server

    with runner.patched_runner(settings(port=9443, trust_proxy=True)):
        assert daemon_module.run_server is not original
        daemon_module.run_server(object(), host="127.0.0.1", port=9443, log_level="debug")
    assert daemon_module.run_server is original
    assert captured["config"].port == 9443
    assert captured.get("ran") is True


def test_serve_refuses_an_insecure_public_bind():
    insecure = settings(host="0.0.0.0")
    with pytest.raises(Exception) as error:
        runner.serve(insecure)
    assert "plaintext" in str(error.value)


def test_serve_sets_env_writes_pid_and_delegates(monkeypatch, tmp_path):
    captured: dict = {}
    fake_upstream(monkeypatch, captured)
    from ultron_unix import activation

    monkeypatch.setattr(activation, "activate", lambda: ["pc_control"])
    monkeypatch.delenv("OPENJARVIS_API_KEY", raising=False)

    pid_path = tmp_path / "server.pid"
    seen: dict = {}
    key = "k" * 32
    settings_obj = settings(port=9555, engine="ollama", model="llama3", pid_file=pid_path,
                            api_key=key)
    import ultron.cli.cli as cli_module

    def cli_main(args, standalone_mode=True, prog_name=None):
        seen["pid"] = pid_path.read_text().strip()
        captured["cli_args"] = args
        captured["cli_env"] = os.environ.get("OPENJARVIS_API_KEY")

    monkeypatch.setattr(cli_module, "main", cli_main)
    code = runner.serve(settings_obj)

    assert code == 0
    assert captured["cli_args"] == ["serve", "--host", "127.0.0.1", "--port", "9555",
                                    "--engine", "ollama", "--model", "llama3"]
    assert captured["cli_env"] == key
    assert seen["pid"] == str(os.getpid())
    assert not pid_path.exists(), "the pid file is cleaned up on exit"


def test_hardening_installs_on_the_wrapped_app(monkeypatch, tmp_path):
    captured: dict = {}
    app_module, _daemon, _cli = fake_upstream(monkeypatch, captured)
    from ultron_unix.host.settings import ServerSettings

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")

    original = app_module.create_app
    with hardening.patched_app_factory(
        ServerSettings(api_key="k" * 32, frontend_dir=dist, state_dir=tmp_path / "state")
    ):
        assert app_module.create_app is not original
        app = app_module.create_app("engine", "model")
    assert app_module.create_app is original
    assert captured["create_app_kwargs"]["api_key"] == "k" * 32
    paths = {getattr(route, "path", "") for route in app.router.routes}
    assert {"/healthz", "/readyz", "/api/platform"} <= paths
    names = [entry.cls.__name__ for entry in app.user_middleware]
    assert names[0] == "SecurityHeaders", "headers must be outermost"


def test_real_upstream_app_is_wrappable_when_installed(tmp_path):
    pytest.importorskip("ultron.server.app")
    from ultron_unix.host.settings import ServerSettings

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    settings_obj = ServerSettings(
        api_key="k" * 32, frontend_dir=dist, state_dir=tmp_path / "state"
    )
    with hardening.patched_app_factory(settings_obj):
        from ultron.server.app import create_app

        try:
            app = create_app("ollama", "llama3")
        except ImportError as exc:  # optional upstream dependency not installed
            pytest.skip(f"upstream app needs an optional dependency: {exc}")
    own = {getattr(route, "path", "") for route in app.router.routes}
    assert {"/healthz", "/readyz", "/api/platform"} <= own
    # Upstream registers its routers lazily, so the real route list is whatever
    # the OpenAPI schema says it is.
    paths = set(app.openapi()["paths"])
    assert any(path.startswith("/v1/") for path in paths)
    assert "/health" in paths or "/healthz" in paths
