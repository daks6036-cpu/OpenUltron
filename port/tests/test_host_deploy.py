"""Deployment artifacts: the files an operator actually installs.

These are text checks on purpose — the goal is that a hardened default cannot be
quietly removed from the unit file, proxy config or image without a test failing.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("yaml")
import yaml  # noqa: E402

DEPLOY = Path(__file__).resolve().parents[1] / "deploy" / "server"
DOCS = Path(__file__).resolve().parents[1] / "docs"


def read(name: str) -> str:
    return (DEPLOY / name).read_text(encoding="utf-8")


# --- systemd ---------------------------------------------------------------


def test_unit_runs_the_ported_server_behind_a_proxy():
    unit = read("ultron-server.service")
    assert "ExecStart=/opt/ultron/.venv/bin/ultron-unix server run" in unit
    assert "--trust-proxy" in unit
    assert "--host 127.0.0.1" in unit
    assert "ExecStartPre=/opt/ultron/.venv/bin/ultron-unix server check" in unit
    assert "User=ultron" in unit
    # A clean exit must still come back: an idle server that exits is down, not done.
    assert "Restart=always" in unit
    assert "Restart=on-failure" not in unit


def test_the_unit_supervises_its_own_health():
    """Process death is systemd's half; a live process with a dead socket is ours."""
    unit = read("ultron-server.service")
    assert "--restart always" in unit
    assert "--health-interval" in unit
    assert "--health-misses" in unit


def test_launchd_keeps_the_macos_server_up():
    import plistlib

    data = plistlib.loads((DEPLOY / "com.openultron.server.plist").read_bytes())
    assert data["Label"] == "com.openultron.server"
    assert data["KeepAlive"] is True
    assert data["RunAtLoad"] is True
    assert data["ThrottleInterval"] >= 1
    arguments = data["ProgramArguments"]
    assert arguments[1:3] == ["server", "run"]
    assert "--restart" in arguments and "always" in arguments
    assert "--trust-proxy" in arguments
    # the state directories are explicit, like the unit's XDG_* environment
    assert "XDG_CONFIG_HOME" in data["EnvironmentVariables"]


def test_unit_hardening_block_is_present():
    unit = read("ultron-server.service")
    for directive in (
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "PrivateDevices=yes",
        "ProtectKernelTunables=yes",
        "RestrictNamespaces=yes",
        "LockPersonality=yes",
        "CapabilityBoundingSet=",
        "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX",
        "ReadWritePaths=/var/lib/ultron",
        "UMask=0077",
    ):
        assert directive in unit, directive


def test_unit_fails_closed_without_its_env_file():
    unit = read("ultron-server.service")
    assert "EnvironmentFile=/etc/ultron/server.env" in unit
    assert "EnvironmentFile=-/etc/ultron/server.env" not in unit


# --- container -------------------------------------------------------------


def test_dockerfile_is_non_root_with_a_healthcheck():
    body = read("Dockerfile")
    assert "USER 10001:10001" in body
    assert "HEALTHCHECK" in body and "/healthz" in body
    assert 'ENTRYPOINT ["ultron-unix", "server"]' in body
    assert '"--trust-proxy"' in body
    assert "npm run build" in body
    assert "rm -rf /var/lib/apt/lists/*" in body
    assert "useradd --uid 10001" in body


def test_compose_is_locked_down():
    compose = yaml.safe_load(read("docker-compose.yml"))
    ultron = compose["services"]["ultron"]
    assert ultron["user"] == "10001:10001"
    assert ultron["read_only"] is True
    assert ultron["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in ultron["security_opt"]
    assert ultron["healthcheck"]["test"][-1].endswith("/healthz")
    assert ultron["stop_grace_period"] == "45s"
    assert ultron["environment"]["ULTRON_SERVER_TRUST_PROXY"] == "1"
    assert "172.16.0.0/12" in ultron["environment"]["ULTRON_SERVER_TRUSTED_PROXIES"]
    assert ultron["ports"] == ["127.0.0.1:8000:8000"], "the public port belongs to the proxy"
    assert any(":ro" in mount for mount in ultron["volumes"])
    assert "ultron-api-key" in compose["secrets"]


def test_compose_caddy_terminates_tls_without_privileges():
    compose = yaml.safe_load(read("docker-compose.yml"))
    caddy = compose["services"]["caddy"]
    assert "443:443" in caddy["ports"]
    assert "no-new-privileges:true" in caddy["security_opt"]
    assert caddy["depends_on"]["ultron"]["condition"] == "service_healthy"


# --- proxies ---------------------------------------------------------------


def test_nginx_terminates_tls_and_streams():
    body = read("nginx.conf")
    assert "listen 443 ssl" in body
    assert "ssl_protocols TLSv1.2 TLSv1.3" in body
    assert "Strict-Transport-Security" in body
    assert "map $http_upgrade $connection_upgrade" in body
    assert "proxy_set_header Upgrade $http_upgrade" in body
    assert "proxy_buffering off" in body
    assert "proxy_read_timeout 3600s" in body
    assert "client_max_body_size 25m" in body
    assert "limit_req_zone" in body and "limit_req_status 429" in body
    assert "X-Forwarded-Proto $scheme" in body
    assert "server_tokens off" in body
    assert "location = /healthz" in body
    assert "return 301 https://" in body


def test_caddyfile_uses_automatic_https_and_passes_streams():
    body = read("Caddyfile")
    assert "reverse_proxy {$ULTRON_UPSTREAM:127.0.0.1:8000}" in body
    assert "flush_interval -1" in body
    assert "request_body" in body and "max_size 25MB" in body
    assert "Strict-Transport-Security" in body
    assert "header_up X-Forwarded-Proto {scheme}" in body
    assert "read_timeout 1h" in body
    assert "acme_ca" in body, "a staging switch must be one uncomment away"


# --- installer -------------------------------------------------------------


def test_env_example_points_at_a_key_file_not_a_key():
    body = read("ultron.env.example")
    assert "ULTRON_SERVER_API_KEY_FILE=" in body
    assert "ULTRON_SERVER_API_KEY=ultron_replace_me" in body
    assert body.count("ULTRON_SERVER_API_KEY=") == 1, "no second inline secret"
    assert "ULTRON_SERVER_ENABLE_DOCS=0" in body


def test_install_script_is_safe_and_idempotent():
    body = read("install-server.sh")
    assert body.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in body
    assert "--dry-run" in body
    assert "id -u" in body, "must refuse to run as a non-root user"
    assert "chmod 0600" in body, "the API key is never group-readable"
    assert "chmod 0640" in body
    assert "systemctl enable --now" in body
    assert "ultron-unix" in body and "server init" in body
    assert "curl -fsS --max-time 5 http://127.0.0.1:8000/healthz" in body


def test_uninstall_script_keeps_state_unless_purged():
    body = read("uninstall-server.sh")
    assert "--purge" in body
    assert "systemctl disable --now" in body
    assert "rm -rf \"$STATE_DIR\" \"$CONFIG_DIR\"" in body


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
@pytest.mark.parametrize("script", ["install-server.sh", "uninstall-server.sh"])
def test_shell_scripts_parse(script):
    result = subprocess.run(
        ["bash", "-n", str(DEPLOY / script)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


# --- documentation ---------------------------------------------------------


def test_operator_docs_cover_the_whole_path():
    body = (DOCS / "server.md").read_text(encoding="utf-8")
    for phrase in (
        "server init",
        "server check",
        "server run",
        "/healthz",
        "/readyz",
        "nginx",
        "Caddy",
        "docker compose",
        "systemd",
        "headless",
        "rate limit",
        "TLS",
    ):
        assert phrase.lower() in body.lower(), phrase
    assert len(body) > 4000


def test_deploy_readme_matches_the_artifacts():
    body = (DEPLOY / "README.md").read_text(encoding="utf-8")
    for name in (
        "ultron-server.service",
        "nginx.conf",
        "Caddyfile",
        "Dockerfile",
        "docker-compose.yml",
        "install-server.sh",
        "ultron.env.example",
    ):
        assert name in body
