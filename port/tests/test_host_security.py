"""Client identity, rate limiting and header policy."""

from __future__ import annotations

from ultron_unix.host import security


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_burst_is_spent_then_refused_with_retry_after():
    limiter = security.RateLimiter(2.0, 3, clock=Clock())
    outcomes = [limiter.check("ip:1.2.3.4")[0] for _ in range(4)]
    assert outcomes == [True, True, True, False]
    allowed, retry_after = limiter.check("ip:1.2.3.4")
    assert allowed is False
    assert retry_after > 0


def test_tokens_refill_over_time():
    clock = Clock()
    limiter = security.RateLimiter(1.0, 1, clock=clock)
    assert limiter.check("k")[0] is True
    assert limiter.check("k")[0] is False
    clock.advance(1.0)
    assert limiter.check("k")[0] is True


def test_budgets_are_per_identity():
    limiter = security.RateLimiter(1.0, 1, clock=Clock())
    assert limiter.check("key:aaa")[0] is True
    assert limiter.check("key:aaa")[0] is False
    assert limiter.check("key:bbb")[0] is True


def test_bucket_table_is_bounded():
    limiter = security.RateLimiter(1.0, 1, max_buckets=20, clock=Clock())
    for index in range(60):
        limiter.check(f"ip:{index}")
    assert limiter.buckets() <= 20


def test_untrusted_forwarded_header_is_ignored():
    client = security.client_from_headers(
        {"x-forwarded-for": "9.9.9.9"}, "1.2.3.4", trust_proxy=False, trusted=[]
    )
    assert client.ip == "1.2.3.4"


def test_trusted_proxy_is_skipped_so_spoofing_does_not_work():
    trusted = security.parse_trusted(("127.0.0.1",))
    spoofed = security.client_from_headers(
        {"x-forwarded-for": "6.6.6.6, 203.0.113.7"},
        # The request arrived from nginx on loopback, which appended the real peer.
        "127.0.0.1",
        trust_proxy=True,
        trusted=trusted,
    )
    assert spoofed.ip == "203.0.113.7"


def test_forwarded_chain_from_an_untrusted_peer_is_ignored():
    trusted = security.parse_trusted(("127.0.0.1",))
    client = security.client_from_headers(
        {"x-forwarded-for": "203.0.113.7"}, "198.51.100.9", trust_proxy=True, trusted=trusted
    )
    assert client.ip == "198.51.100.9"


def test_trusted_networks_accept_cidr():
    trusted = security.parse_trusted(("10.0.0.0/8", "::1"))
    assert security.is_trusted_proxy("10.4.5.6", trusted) is True
    assert security.is_trusted_proxy("11.0.0.1", trusted) is False
    assert security.is_trusted_proxy("::1", trusted) is True
    assert security.is_trusted_proxy("not-an-ip", trusted) is False


def test_api_key_identity_beats_address():
    client = security.client_from_headers(
        {"authorization": "Bearer ultron_abc123"},
        "1.2.3.4",
        trust_proxy=False,
        trusted=[],
    )
    assert client.identity.startswith("key:sha256:")
    anonymous = security.client_from_headers({}, "1.2.3.4", trust_proxy=False, trusted=[])
    assert anonymous.identity == "ip:1.2.3.4"


def test_https_detection():
    assert security.is_https({}, tls_enabled=True, trust_proxy=False) is True
    assert security.is_https({}, tls_enabled=False, trust_proxy=False) is False
    assert (
        security.is_https(
            {"x-forwarded-proto": "https"}, tls_enabled=False, trust_proxy=True
        )
        is True
    )
    # Without --trust-proxy the header is just a claim.
    assert (
        security.is_https(
            {"x-forwarded-proto": "https"}, tls_enabled=False, trust_proxy=False
        )
        is False
    )


def test_hsts_only_over_tls_and_csp_always():
    plain = security.security_headers(https=False)
    secure = security.security_headers(https=True)
    assert "Strict-Transport-Security" not in plain
    assert secure["Strict-Transport-Security"].startswith("max-age=")
    assert "default-src 'self'" in secure["Content-Security-Policy"]
    assert secure["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in secure["Content-Security-Policy"]


def test_health_paths_are_recognised():
    for path in ("/healthz", "/readyz", "/health", "/robots.txt"):
        assert security.is_health_path(path) is True
    assert security.is_health_path("/v1/chat") is False
