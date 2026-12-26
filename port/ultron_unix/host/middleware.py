"""Pure-ASGI middleware for the hosted server.

Written against the ASGI protocol directly rather than Starlette's
``BaseHTTPMiddleware`` so that streaming replies and WebSocket upgrades pass
through untouched — Ultron's chat is a stream, and a buffering middleware would
turn token-by-token output into one late blob.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

from ultron_unix.host.security import (
    RateLimiter,
    client_from_headers,
    is_health_path,
    is_https,
    is_trusted_proxy,
    parse_trusted,
    security_headers,
)

logger = logging.getLogger("ultron_unix.host")
access_logger = logging.getLogger("ultron_unix.host.access")

DOC_PATHS = ("/docs", "/redoc", "/openapi.json")


def headers_dict(scope: dict[str, Any]) -> dict[str, str]:
    """Lower-cased header map from an ASGI scope."""
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers") or []
    }


def peer_ip(scope: dict[str, Any]) -> str:
    client = scope.get("client") or ("", 0)
    return client[0] or ""


async def _send_json(
    send: Any,
    status: int,
    payload: dict[str, Any],
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps(payload).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("latin-1")),
    ]
    for key, value in extra_headers or []:
        headers.append((key, value))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class SecurityHeaders:
    """Adds the browser-side hardening headers to every HTTP response."""

    def __init__(self, app: Any, *, tls_enabled: bool = False, trust_proxy: bool = False) -> None:
        self.app = app
        self.tls_enabled = tls_enabled
        self.trust_proxy = trust_proxy

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        https = is_https(
            headers_dict(scope), tls_enabled=self.tls_enabled, trust_proxy=self.trust_proxy
        )
        add = {key.lower(): value for key, value in security_headers(https=https).items()}

        async def send_with_headers(message: dict) -> None:
            if message["type"] == "http.response.start":
                present = {key.decode("latin-1").lower() for key, _ in message.get("headers", [])}
                extra = [
                    (key.encode("latin-1"), value.encode("latin-1"))
                    for key, value in add.items()
                    if key not in present
                ]
                message = {**message, "headers": list(message.get("headers", [])) + extra}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RequestContext:
    """Gives every request an id, logs one line for it, and echoes the id back."""

    def __init__(self, app: Any, *, access_log: bool = True) -> None:
        self.app = app
        self.access_log = access_log

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = headers_dict(scope)
        request_id = incoming.get("x-request-id") or uuid.uuid4().hex[:16]
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status_holder: dict[str, int] = {}

        async def send_with_id(message: dict) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                message = {
                    **message,
                    "headers": list(message.get("headers", []))
                    + [(b"x-request-id", request_id.encode("latin-1"))],
                }
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            if self.access_log:
                duration_ms = (time.perf_counter() - started) * 1000
                # Only the path is logged: query strings can carry tokens.
                access_logger.info(
                    "%s %s %s %s %.1fms",
                    peer_ip(scope) or "-",
                    scope.get("method", "-"),
                    scope.get("path", "-"),
                    status_holder.get("status", 0),
                    duration_ms,
                )


class RateLimit:
    """Token-bucket throttle per client, answered with 429 + Retry-After."""

    def __init__(
        self,
        app: Any,
        *,
        limiter: RateLimiter,
        trust_proxy: bool = False,
        trusted_proxies: tuple[str, ...] = ("127.0.0.1", "::1"),
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.trust_proxy = trust_proxy
        self.trusted = parse_trusted(trusted_proxies)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or is_health_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        identity = client_from_headers(
            headers_dict(scope),
            peer_ip(scope),
            trust_proxy=self.trust_proxy,
            trusted=self.trusted,
        ).identity
        allowed, retry_after = self.limiter.check(identity)
        if allowed:
            await self.app(scope, receive, send)
            return
        logger.warning("rate limited %s (retry in %.1fs)", identity, retry_after)
        await _send_json(
            send,
            429,
            {"detail": "Too many requests", "retry_after": retry_after},
            extra_headers=[
                (b"retry-after", str(max(1, int(retry_after))).encode("latin-1")),
            ],
        )


class BodyLimit:
    """Rejects oversized uploads before they are buffered or streamed in."""

    def __init__(self, app: Any, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = int(max_bytes)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = headers_dict(scope).get("content-length")
        if declared and declared.isdigit() and int(declared) > self.max_bytes:
            await _send_json(
                send,
                413,
                {
                    "detail": f"Request body larger than {self.max_bytes // (1024 * 1024)} MB",
                    "limit_bytes": self.max_bytes,
                },
            )
            return
        received = 0

        async def limited_receive() -> dict:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _BodyTooLarge:
            await _send_json(send, 413, {"detail": "Request body limit exceeded"})


class _BodyTooLarge(BaseException):
    """Internal signal raised by BodyLimit's receive wrapper.

    Derived from ``BaseException`` on purpose: FastAPI wraps body reads in
    ``except Exception`` and would turn an over-limit upload into a confusing
    400 "error parsing the body" instead of the honest 413 this middleware sends.
    """


class DocsGate:
    """Hides /docs, /redoc and /openapi.json unless explicitly enabled."""

    def __init__(self, app: Any, *, enabled: bool = False) -> None:
        self.app = app
        self.enabled = enabled

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if (
            not self.enabled
            and scope["type"] == "http"
            and scope.get("path", "").rstrip("/") in {path.rstrip("/") for path in DOC_PATHS}
        ):
            await _send_json(send, 404, {"detail": "Not Found"})
            return
        await self.app(scope, receive, send)


def build_stack(app: Any, settings: Any) -> Any:
    """Wrap *app* in the middleware stack, innermost first.

    Order matters: headers and request ids wrap everything (so error replies get
    them), rate limiting sits before body reading, and the docs gate is cheap.
    """
    wrapped = DocsGate(app, enabled=settings.enable_docs)
    wrapped = BodyLimit(wrapped, max_bytes=settings.max_body_mb * 1024 * 1024)
    wrapped = RateLimit(
        wrapped,
        limiter=RateLimiter(settings.rate_limit_rps, settings.rate_burst),
        trust_proxy=settings.trust_proxy,
        trusted_proxies=settings.trusted_proxies,
    )
    wrapped = RequestContext(wrapped, access_log=settings.access_log)
    wrapped = SecurityHeaders(
        wrapped, tls_enabled=settings.tls_enabled, trust_proxy=settings.trust_proxy
    )
    return wrapped


__all__ = [
    "BodyLimit",
    "DocsGate",
    "RateLimit",
    "RequestContext",
    "SecurityHeaders",
    "build_stack",
    "headers_dict",
    "is_trusted_proxy",
    "peer_ip",
]
