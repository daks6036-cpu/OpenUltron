"""Proxy trust: who is calling, and when upstream's localhost guard is waived."""

from __future__ import annotations

from ultron_unix.host import proxy

TRUSTED = ("127.0.0.1", "::1", "10.0.0.0/8")


def test_peer_trust_matches_ips_and_cidrs():
    assert proxy.peer_is_trusted("127.0.0.1", TRUSTED) is True
    assert proxy.peer_is_trusted("10.4.5.6", TRUSTED) is True
    assert proxy.peer_is_trusted("203.0.113.7", TRUSTED) is False
    assert proxy.peer_is_trusted("not-an-ip", TRUSTED) is False
    assert proxy.peer_is_trusted("", TRUSTED) is False


def test_forwarded_chain_is_walked_from_the_right():
    headers = {"x-forwarded-for": "6.6.6.6, 203.0.113.7, 127.0.0.1"}
    assert proxy.resolve_client(headers, "127.0.0.1", TRUSTED) == "203.0.113.7"


def test_forgery_from_an_untrusted_peer_is_ignored():
    headers = {"x-forwarded-for": "10.9.9.9"}
    assert proxy.resolve_client(headers, "198.51.100.9", TRUSTED) == "198.51.100.9"


def test_missing_header_falls_back_to_the_peer():
    assert proxy.resolve_client({}, "127.0.0.1", TRUSTED) == "127.0.0.1"


class FakePhoneLink:
    """Stand-in for ultron.phone_link.is_local (no upstream install needed)."""

    @staticmethod
    def is_local(headers) -> bool:  # noqa: ANN001
        return False


def test_guard_is_waived_only_inside_a_trusted_request():
    link = FakePhoneLink()
    patched, restore = proxy.patch_is_local(link, True)
    try:
        assert patched({}) is False, "outside a request, upstream's answer stands"
        token = proxy.TRUSTED_REQUEST.set(True)
        try:
            assert patched({}) is True, "a trusted proxy is first-party"
        finally:
            proxy.TRUSTED_REQUEST.reset(token)
    finally:
        restore()
    assert link.is_local is FakePhoneLink.is_local, "the original is restored"


def test_no_patch_without_trust_proxy():
    link = FakePhoneLink()
    returned, restore = proxy.patch_is_local(link, False)
    assert returned is FakePhoneLink.is_local
    restore()  # idempotent no-op


def test_context_middleware_sets_trust_and_rewrites_client():
    seen: dict = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"]
        seen["trusted"] = proxy.trusted_request()
        seen["real"] = proxy.REAL_CLIENT.get()

    middleware = proxy.ProxyContext(app, trust_proxy=True, trusted_proxies=TRUSTED)
    scope = {
        "type": "http",
        "client": ("127.0.0.1", 51234),
        "headers": [(b"x-forwarded-for", b"203.0.113.7")],
    }
    import asyncio

    asyncio.run(middleware(scope, None, None))
    assert seen == {"client": ("203.0.113.7", 0), "trusted": True, "real": "203.0.113.7"}
    assert proxy.trusted_request() is False, "the context is reset after the request"


def test_untrusted_peer_keeps_its_own_address_and_verdict():
    seen: dict = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"]
        seen["trusted"] = proxy.trusted_request()

    middleware = proxy.ProxyContext(app, trust_proxy=True, trusted_proxies=TRUSTED)
    scope = {
        "type": "http",
        "client": ("198.51.100.9", 4444),
        "headers": [(b"x-forwarded-for", b"1.2.3.4")],
    }
    import asyncio

    asyncio.run(middleware(scope, None, None))
    assert seen == {"client": ("198.51.100.9", 4444), "trusted": False}


def test_trust_proxy_off_never_rewrites():
    seen: dict = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"]
        seen["trusted"] = proxy.trusted_request()

    middleware = proxy.ProxyContext(app, trust_proxy=False, trusted_proxies=TRUSTED)
    scope = {
        "type": "http",
        "client": ("127.0.0.1", 1000),
        "headers": [(b"x-forwarded-for", b"203.0.113.7")],
    }
    import asyncio

    asyncio.run(middleware(scope, None, None))
    assert seen == {"client": ("127.0.0.1", 1000), "trusted": False}
