"""Resolving the real client behind a proxy — once, in one place.

Two things have to happen before anything else in the stack looks at a request:

1. **Who is calling.** With a reverse proxy in front, the socket peer is always
   the proxy; the real address is in ``X-Forwarded-For``. The port does this
   itself instead of letting uvicorn rewrite ``scope["client"]``, because the
   rewrite destroys the one fact trust decisions need: whether the socket peer
   is a proxy we declared.

2. **Upstream's "addressed to this PC" guard.** ``ultron.phone_link`` refuses any
   request whose ``Host`` is not localhost or that carries ``X-Forwarded-For``
   (how ``tailscale serve`` marks a relayed request) unless it presents the phone
   pairing key. That is right for the desktop app and fatal for a hosted one: a
   proxy always adds the header and a public hostname is never ``localhost``, so
   every request — ``/healthz`` included — would be answered 403.

   The port keeps the guard for direct requests and adds one precise exception:
   a request whose socket peer is in ``trusted_proxies`` (only possible with
   ``--trust-proxy``) is first-party. This is not an authentication bypass —
   ``/v1/`` and ``/api/`` still require the API key, docs are hidden, and only
   the declared proxies can reach the port. The decision travels in a context
   variable, so an untrusted peer keeps upstream's refusal no matter what
   headers it forges.
"""

from __future__ import annotations

import contextvars
import ipaddress

from ultron_unix.host.security import parse_trusted

#: True while handling a request that demonstrably came through a trusted proxy.
TRUSTED_REQUEST: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "ultron_trusted_request", default=False
)

#: The address the request is attributed to, after resolving forwarded headers.
REAL_CLIENT: contextvars.ContextVar[str] = contextvars.ContextVar(
    "ultron_real_client", default=""
)


def trusted_request() -> bool:
    """Whether the request being handled arrived through a trusted proxy."""
    return TRUSTED_REQUEST.get()


def peer_is_trusted(peer: str, trusted: tuple[str, ...]) -> bool:
    """Is *peer* one of the declared proxies (bare IP or CIDR)?"""
    if not peer:
        return False
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(
        network.version == address.version and address in network
        for network in parse_trusted(trusted)
    )


def resolve_client(headers: dict[str, str], peer: str, trusted: tuple[str, ...]) -> str:
    """The real client: the rightmost ``X-Forwarded-For`` hop we did not add."""
    if not peer_is_trusted(peer, trusted):
        return peer
    hops = [hop.strip() for hop in headers.get("x-forwarded-for", "").split(",") if hop.strip()]
    for hop in reversed(hops):
        if not peer_is_trusted(hop, trusted):
            return hop
    return hops[0] if hops else peer


class ProxyContext:
    """ASGI middleware: decide proxy trust, then rewrite ``scope["client"]``.

    Runs outside logging, rate limiting and upstream's guard, so all three see
    the same client address and the same trust verdict.
    """

    def __init__(
        self, app, *, trust_proxy: bool = False, trusted_proxies: tuple[str, ...] = ()
    ) -> None:  # noqa: ANN001 - ASGI app
        self.app = app
        self.trust_proxy = trust_proxy
        self.trusted = tuple(trusted_proxies)

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        raw_peer = (scope.get("client") or ("", 0))[0]
        trusted = self.trust_proxy and peer_is_trusted(raw_peer, self.trusted)
        if trusted:
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in scope.get("headers") or []
            }
            real = resolve_client(headers, raw_peer, self.trusted)
            if real and real != raw_peer:
                scope = {**scope, "client": (real, 0)}

        token = TRUSTED_REQUEST.set(trusted)
        client_token = REAL_CLIENT.set((scope.get("client") or ("", 0))[0])
        try:
            await self.app(scope, receive, send)
        finally:
            TRUSTED_REQUEST.reset(token)
            REAL_CLIENT.reset(client_token)


def patch_is_local(phone_link, trust_proxy: bool):  # noqa: ANN001, ANN201
    """Patch ``phone_link.is_local`` so proxied requests count as first-party.

    Returns ``(patched_callable, restore)``. With ``trust_proxy`` off the original
    function is returned untouched: a direct deployment keeps upstream's refusal
    for every off-host request, including one that forges ``X-Forwarded-For``.
    """
    original = phone_link.is_local
    if not trust_proxy:
        return original, lambda: None

    def is_local(headers) -> bool:  # noqa: ANN001
        return TRUSTED_REQUEST.get() or original(headers)

    phone_link.is_local = is_local

    def restore() -> None:
        phone_link.is_local = original

    return is_local, restore


__all__ = [
    "REAL_CLIENT",
    "TRUSTED_REQUEST",
    "ProxyContext",
    "patch_is_local",
    "peer_is_trusted",
    "resolve_client",
    "trusted_request",
]
