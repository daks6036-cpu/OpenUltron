"""The hardening stack, exercised with a real FastAPI app over ASGI."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron_unix.host import hardening  # noqa: E402
from ultron_unix.host.settings import ServerSettings  # noqa: E402


@pytest.fixture
def dist(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><div id=app></div>", encoding="utf-8")
    (root / "assets" / "app-abc123.js").write_text("console.log('ui')", encoding="utf-8")
    (root / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    return root


def build(dist, **overrides):
    defaults = dict(
        api_key="k" * 32,
        api_key_file=None,
        frontend_dir=dist,
        state_dir=dist.parent / "state",
    )
    defaults.update(overrides)
    settings = ServerSettings(**defaults)
    app = FastAPI()

    @app.get("/api/echo")
    def echo() -> dict:
        return {"ok": True}

    @app.post("/api/echo")
    async def echo_post(payload: dict) -> dict:
        return {"size": len(payload.get("text", ""))}

    @app.get("/api/boom")
    def boom():
        return JSONResponse({"detail": "nope"}, status_code=500)

    hardening.install(app, settings)
    return TestClient(app), settings


def test_security_headers_on_success_and_failure(dist):
    client, _ = build(dist)
    for path in ("/api/echo", "/api/boom", "/definitely-not-here.json"):
        response = client.get(path, headers={"accept": "application/json"})
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert "content-security-policy" in response.headers


def test_request_id_is_generated_and_echoed(dist):
    client, _ = build(dist)
    response = client.get("/api/echo")
    assert response.headers["x-request-id"]
    kept = client.get("/api/echo", headers={"x-request-id": "abc123"})
    assert kept.headers["x-request-id"] == "abc123"


def test_rate_limit_answers_429_with_retry_after(dist):
    client, _ = build(dist, rate_limit_rps=0.001, rate_burst=2)
    statuses = [client.get("/api/echo").status_code for _ in range(4)]
    assert statuses[:2] == [200, 200]
    assert 429 in statuses
    limited = client.get("/api/echo")
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    assert limited.json()["detail"] == "Too many requests"


def test_health_endpoints_are_never_rate_limited(dist):
    client, _ = build(dist, rate_limit_rps=0.001, rate_burst=1)
    assert [client.get("/healthz").status_code for _ in range(5)] == [200] * 5
    assert client.get("/readyz").status_code == 200


def test_body_limit_rejects_declared_and_streamed_payloads(dist):
    client, _ = build(dist, max_body_mb=1)
    declared = client.post("/api/echo", json={"text": "x" * (1024 * 1024)})
    assert declared.status_code == 413

    def chunks():
        for _ in range(8):
            yield b"x" * (256 * 1024)

    streamed = client.post("/api/echo", content=chunks())
    assert streamed.status_code == 413


def test_docs_are_hidden_unless_enabled(dist):
    hidden, _ = build(dist)
    assert hidden.get("/docs").status_code == 404
    assert hidden.get("/openapi.json").status_code == 404

    shown, _ = build(dist, enable_docs=True)
    assert shown.get("/openapi.json").status_code == 200


def test_spa_routes_get_index_but_assets_are_real(dist):
    client, _ = build(dist)
    deep_link = client.get("/conversations/42", headers={"accept": "text/html"})
    assert deep_link.status_code == 200
    assert "<div id=app>" in deep_link.text
    assert deep_link.headers["cache-control"].startswith("no-store")

    asset = client.get("/assets/app-abc123.js")
    assert asset.status_code == 200
    assert asset.headers["cache-control"].endswith("immutable")

    missing_asset = client.get("/assets/gone-000.js")
    assert missing_asset.status_code == 404


def test_json_clients_are_not_served_html(dist):
    client, _ = build(dist)
    response = client.get("/nope", headers={"accept": "application/json"})
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_api_routes_are_not_swallowed_by_the_spa(dist):
    client, _ = build(dist)
    assert client.get("/api/echo", headers={"accept": "text/html"}).json() == {"ok": True}


def test_readyz_reports_unwritable_state(tmp_path, dist):
    blocker = tmp_path / "state-file"
    blocker.write_text("not a directory", encoding="utf-8")
    client, _ = build(dist, state_dir=blocker)
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["state_dir"]["ok"] is False


def test_robots_txt_disallows_everything(dist):
    client, _ = build(dist)
    response = client.get("/robots.txt")
    assert response.status_code == 200
    assert "Disallow: /" in response.text


def test_platform_report_is_gated_behind_api_prefix(dist):
    client, _ = build(dist)
    response = client.get("/api/platform")
    assert response.status_code == 200
    payload = response.json()
    assert payload["headless"] is True
    assert "server" in payload and "capabilities" in payload
    assert "k" * 32 not in response.text, "the API key must never be served"
