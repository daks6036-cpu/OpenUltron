"""Rate limiting, client identity and response headers for an exposed server.

Three jobs, all of them about not being the weak link once the port is open to
the internet:

* keep one noisy or hostile client from starving the model,
* attribute a request to a real client even behind a proxy, without trusting a
  header anyone can forge,
* send the headers that stop a browser doing something unhelpful with Ultron.
"""

from __future__ import annotations

import ipaddress
import threading
import time
from dataclasses import dataclass, field

from ultron_unix.host.secrets import fingerprint

# Paths that must answer without consuming budget or auth: a load balancer or
# systemd-watchdog probe cannot be throttled out of its own health check.
HEALTH_PATHS = ("/healthz", "/readyz", "/livez", "/health", "/robots.txt")

BASE_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    # The SPA is same-origin only: no CDNs, no inline scripts. Inline styles are
    # allowed because Tailwind/Katex emit style attributes.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' ws: wss:; "
        "media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; "
        "form-action 'self'"
    ),
}

HSTS_VALUE = "max-age=31536000; includeSubDomains"


def is_health_path(path: str) -> bool:
    return path in HEALTH_PATHS


def parse_trusted(entries: tuple[str, ...] | list[str]) -> list[ipaddress._BaseNetwork]:
    """Trusted proxy entries as networks; bare IPs become /32 or /128."""
    networks: list[ipaddress._BaseNetwork] = []
    for entry in entries:
        cleaned = entry.strip()
        if not cleaned:
            continue
        try:
            networks.append(ipaddress.ip_network(cleaned, strict=False))
        except ValueError:
            continue
    return networks


def _ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def is_trusted_proxy(peer: str, networks: list[ipaddress._BaseNetwork]) -> bool:
    address = _ip(peer)
    if address is None:
        return False
    return any(address in network for network in networks if network.version == address.version)


@dataclass(frozen=True)
class Client:
    """Who is calling: the address Ultron attributes it to, plus the key id."""

    ip: str
    forwarded_for: str = ""
    key_fingerprint: str = "none"

    @property
    def identity(self) -> str:
        """Bucketing key for the rate limiter.

        The API key fingerprint wins over the address so that many users behind
        one NAT each get their own budget, and a single user cannot double their
        budget by rotating addresses.
        """
        if self.key_fingerprint and self.key_fingerprint != "none":
            return f"key:{self.key_fingerprint}"
        return f"ip:{self.ip}"


def client_from_headers(
    headers: dict[str, str],
    peer: str,
    *,
    trust_proxy: bool,
    trusted: list[ipaddress._BaseNetwork],
) -> Client:
    """Work out the real client address, honouring X-Forwarded-For only from a proxy we trust."""
    authorization = headers.get("authorization", "")
    token = authorization.partition(" ")[2].strip() if authorization else ""
    key_id = fingerprint(token) if token else "none"

    forwarded = headers.get("x-forwarded-for", "")
    if trust_proxy and is_trusted_proxy(peer, trusted):
        address = _rightmost_untrusted(forwarded, trusted) or peer
    else:
        address = peer
    return Client(ip=address, forwarded_for=forwarded, key_fingerprint=key_id)


def _rightmost_untrusted(forwarded: str, trusted: list[ipaddress._BaseNetwork]) -> str:
    """Walk X-Forwarded-For from the right, skipping every trusted hop."""
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    for hop in reversed(hops):
        if not is_trusted_proxy(hop, trusted):
            return hop
    return hops[0] if hops else ""


def is_https(headers: dict[str, str], *, tls_enabled: bool, trust_proxy: bool) -> bool:
    """Whether this request reached the user over TLS (directly or via a trusted proxy)."""
    if tls_enabled:
        return True
    if trust_proxy:
        return headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"
    return False


def security_headers(*, https: bool) -> dict[str, str]:
    headers = dict(BASE_HEADERS)
    if https:
        headers["Strict-Transport-Security"] = HSTS_VALUE
    return headers


@dataclass
class _Bucket:
    tokens: float
    updated: float = field(default_factory=time.monotonic)


class RateLimiter:
    """Thread-safe token bucket: *rps* refill, *burst* capacity, per identity.

    Buckets are per process. With several workers, each gets its own budget —
    the shipped nginx config adds a global ``limit_req`` zone for that case.
    """

    def __init__(
        self,
        rps: float,
        burst: int,
        *,
        max_buckets: int = 10_000,
        clock: "callable[[], float]" = time.monotonic,
    ) -> None:
        self.rps = float(rps)
        self.burst = float(max(1, burst))
        self.max_buckets = max_buckets
        self._clock = clock
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def check(self, identity: str, *, cost: float = 1.0) -> tuple[bool, float]:
        """Consume *cost* from the bucket. Returns (allowed, retry_after_seconds)."""
        now = self._clock()
        with self._lock:
            bucket = self._buckets.get(identity)
            if bucket is None:
                if len(self._buckets) >= self.max_buckets:
                    self._evict_locked()
                bucket = _Bucket(tokens=self.burst, updated=now)
                self._buckets[identity] = bucket
            elapsed = max(0.0, now - bucket.updated)
            bucket.tokens = min(self.burst, bucket.tokens + elapsed * self.rps)
            bucket.updated = now
            if bucket.tokens >= cost:
                bucket.tokens -= cost
                return True, 0.0
            missing = cost - bucket.tokens
            retry_after = missing / self.rps if self.rps else 60.0
            return False, round(retry_after, 3)

    def _evict_locked(self) -> None:
        """Drop the least recently touched tenth of the table."""
        drop = max(1, self.max_buckets // 10)
        for identity in list(self._buckets)[:drop]:
            self._buckets.pop(identity, None)

    def buckets(self) -> int:
        with self._lock:
            return len(self._buckets)


__all__ = [
    "BASE_HEADERS",
    "HEALTH_PATHS",
    "HSTS_VALUE",
    "Client",
    "RateLimiter",
    "client_from_headers",
    "is_health_path",
    "is_https",
    "is_trusted_proxy",
    "parse_trusted",
    "security_headers",
]
