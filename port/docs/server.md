# Running Ultron as a server

This is the headless host deployment: Ultron runs on a Linux box you reach over
HTTPS (a VPS, a homelab machine, a container), with no desktop session, no tray
icon and no orb. The desktop-only features report themselves unavailable instead
of crashing; everything else — chat, tools, agents, memory, MCP, streaming — is
the real upstream application, running through the ported Unix layer.

Two facts up front:

* The API key is the whole security boundary. Anyone holding it can run shell
  commands on that machine through Ultron's tools. Treat it like an SSH key.
* The process binds **127.0.0.1**. TLS and the public port belong to nginx or
  Caddy. Binding a public address without TLS is refused unless you pass
  `--allow-insecure` on purpose.

---

## 1. Install

```bash
git clone https://github.com/daks6036-cpu/OpenUltron /opt/ultron
cd /opt/ultron

python3 -m venv .venv
.venv/bin/pip install .                 # upstream Ultron
.venv/bin/pip install -e ./port[server] # the port + FastAPI/uvicorn

# the web UI (skip for an API-only deployment)
cd frontend && npm ci && npm run build && cd ..
```

`[server]` is the extra that pulls in FastAPI and uvicorn. Without it
`ultron-unix server check` says so instead of failing later.

On a normal systemd host you can let the installer do all of the above:

```bash
sudo port/deploy/server/install-server.sh --domain ultron.example.com
```

It creates the `ultron` user, the venv, `/etc/ultron`, a 0600 API key, the unit
and (when the domain is given) the nginx site. `--dry-run` prints every action
first; re-running it upgrades in place and keeps the existing key.

## 2. Configure

```bash
ultron-unix server init            # writes config.toml + a 0600 api-key
ultron-unix server check           # preflight: every failure names its fix
ultron-unix server env | less      # resolved settings, key shown as a fingerprint
```

`init` writes two files under `${XDG_CONFIG_HOME:-~/.config}/ultron/`:

| file | contents | mode |
| --- | --- | --- |
| `server.toml` | host, port, limits, origins | 0644 |
| `api-key` | the 256-bit API key | 0600 |

Precedence is **flags > `ULTRON_SERVER_*` environment > `server.toml` > defaults**,
so a container can be configured entirely from the environment.

```toml
[server]
host = "127.0.0.1"
port = 8000
trust_proxy = true
trusted_proxies = ["127.0.0.1", "::1"]
allowed_origins = ["https://ultron.example.com"]
rate_limit_rps = 20
rate_burst = 40
max_body_mb = 25
frontend_dir = "/opt/ultron/frontend/dist"
```

The API key is read from `ULTRON_SERVER_API_KEY`, else from
`ULTRON_SERVER_API_KEY_FILE` (default: the `api-key` file next to the config).
The ported server exports it as `OPENJARVIS_API_KEY` before handing over to
upstream, which is where upstream's own auth middleware and WebSocket handshake
read it — one key, one place, enforced in both layers.

### The refusals

`server run` validates the settings and refuses to start when:

| condition | why |
| --- | --- |
| non-loopback bind, no API key | every tool would be open to the network |
| non-loopback bind, no TLS and no `--trust-proxy` | the key and every prompt would cross the network in clear |
| `tls_cert` without `tls_key` (or a missing file) | half-configured TLS fails at the first handshake |
| wildcard CORS origin on a non-loopback bind | any website could drive the API from a visitor's browser |
| docs enabled while exposed | `/docs` is a complete route map for a scanner |

Each refusal names the flag that satisfies it. `--allow-insecure` exists for a
trusted private network and is the only way past the first two.

## 3. Run

```bash
# in front of nginx/Caddy (the normal case)
ultron-unix server run --trust-proxy --allowed-origins https://ultron.example.com

# direct TLS, no proxy
ultron-unix server run --host 0.0.0.0 \
    --tls-cert /etc/letsencrypt/live/ultron.example.com/fullchain.pem \
    --tls-key  /etc/letsencrypt/live/ultron.example.com/privkey.pem

# private network, no TLS (deliberately insecure)
ultron-unix server run --host 0.0.0.0 --allow-insecure
```

`server run` performs the preflight first, then starts uvicorn through upstream's
own `run_server` seam, so `ultron ps`, `ultron stop` and the desktop app's server
state keep working. `SIGTERM` drains in-flight streams for `shutdown_timeout`
seconds (default 20) before exiting — that is what makes `systemctl restart`
during a long answer a non-event.

### Health and readiness

| path | auth | meaning |
| --- | --- | --- |
| `/healthz` | none | the process is up. Always 200, never touches the model |
| `/readyz` | none | state dir writable, key present when exposed. 503 with a `checks` body when not |
| `/robots.txt` | none | `Disallow: /` |
| `/api/version` | API key | ported version, Python, startup time |
| `/api/platform` | API key | capability matrix, resolved limits, state paths |

`/readyz` deliberately does **not** call the model: a slow Ollama would otherwise
restart a perfectly healthy server. Both are excluded from the rate limiter so a
probe can never rate-limit itself out.

### Keeping it up (so it cannot "expire")

A server goes down in two different ways, and they need two different fixes:

| what happened | who brings it back |
| --- | --- |
| the process died (crash, OOM kill, reboot, closed terminal) | the service manager — `Restart=always` in systemd, `KeepAlive` in launchd, `restart: unless-stopped` in compose |
| the process is alive but the socket stopped answering (wedged worker, hung engine client, half-closed listener) | `--restart`, the supervisor built into `server run` |
| you are running it by hand, no service manager | `--restart always` — the supervisor *is* the process manager |

```bash
# keep it reachable with no service manager at all:
ultron-unix server run --restart always --allowed-origins https://ultron.example.com

# what that prints, and what it does:
#   supervising: restart always, checking http://127.0.0.1:8000/healthz every 30 s
```

`--restart` starts the server as a child of a small parent that

* restarts it when it exits (`always`), or only when it fails (`on-failure`),
* polls `/healthz` every `--health-interval` seconds and restarts it after
  `--health-misses` misses in a row — this is the case nothing else catches,
  because the process never exits,
* backs off: 3 s, 6 s, 12 s … up to `--max-backoff` (60 s), so a crash loop
  cannot hammer the model endpoint; `--max-restarts N` gives up after N tries
  (default 0 = forever),
* forwards `SIGTERM`/`SIGINT` to the child, so `Ctrl-C` and `systemctl stop`
  still drain in-flight streams instead of cutting them off.

The shipped unit and LaunchAgent use **both** halves (`Restart=always` /
`KeepAlive` plus `--restart always`), and `Restart=always` rather than
`on-failure` on purpose: a server that exits cleanly is still a server that is
gone.

The health URL defaults to `http://<host>:<port>/healthz`, with `0.0.0.0` and
`::` rewritten to `127.0.0.1`, so the poll stays on the loopback interface and
needs no API key (`/healthz` is unauthenticated and model-free by design).
`--no-health` keeps the restart-on-exit behaviour without polling, and
`--health-url` points it somewhere else (a proxy's `/readyz`, a remote check).

## 4. Put TLS in front

Three supported shapes, all shipped in `port/deploy/server/`:

**nginx** (`nginx.conf`) — TLS 1.2/1.3, HSTS, `limit_req` per IP, WebSocket
upgrade map, buffering off, 1 h read timeout. This is the reference config:
copy it, change the hostname, `nginx -t`, reload.

**Caddy** (`Caddyfile`) — automatic certificates and renewal, HTTP/3, no
explicit WebSocket config needed. Suitable for a small VPS where you do not want
to think about renewal.

**Direct TLS** — `--tls-cert/--tls-key`, no proxy. Fewer moving parts; you lose
the proxy's shared rate-limit zone and its access log. Then drop
`--trust-proxy` so forged `X-Forwarded-*` headers are ignored.

### Why `--trust-proxy` is not optional behind a proxy

Upstream carries a first-party guard (`ultron.phone_link`): a request whose
`Host` is not localhost, or that carries `X-Forwarded-For`, is refused with
**403 "Host not allowed"** unless it presents the phone pairing key. That is
right for the desktop app — it is how `tailscale serve` is kept from exposing
Ultron to a tailnet — and it would break every hosted deployment, because a
proxy always adds `X-Forwarded-For` and a public domain is never `localhost`.

The port therefore resolves forwarded headers itself (`ultron_unix.host.proxy`)
and keeps the socket peer long enough to decide trust: a request whose peer is
in `trusted_proxies` counts as first-party, everything else keeps upstream's
refusal. That is not an authentication bypass — `/v1/` and `/api/` still need the
API key, docs stay hidden, and only the declared proxies can reach the port.
`proxy_headers` is deliberately off in uvicorn: if it rewrote the client first,
the peer would be gone and no trust decision would be possible.

Start the server **without** `--trust-proxy` and a proxied request gets 403; with
it, the same request works. Both paths are covered by `tests/test_host_proxy.py`.

Whatever you choose, only the proxy may set `X-Forwarded-For`. The server trusts
that header only when the peer address matches `trusted_proxies` (default
`127.0.0.1`, `::1`) and walks the chain from the right, so a client-supplied
value cannot change who it appears to be.

## 5. systemd

```bash
sudo install -m 0644 port/deploy/server/ultron-server.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now ultron-server
journalctl -u ultron-server -f
```

The unit (`User=ultron`, `NoNewPrivileges`, `ProtectSystem=strict`,
`ProtectHome`, `PrivateTmp`, empty `CapabilityBoundingSet`,
`RestrictAddressFamilies`, `@system-service` syscall filter) reads
`/etc/ultron/server.env` **without** the optional `-` prefix: a missing env file
must fail loudly, because a started-but-unauthenticated server is harder to
notice than a stopped one. `ExecStartPre` runs `server check`, so a bad
certificate path or busy port stops the unit instead of looping.

`StateDirectory=ultron` gives `/var/lib/ultron` (mode 0700) and
`XDG_*_HOME` points there, which is where sessions, state and the pid file live.

## 6. Containers

```bash
docker build -f port/deploy/server/Dockerfile -t ultron-server .
docker run --rm -p 127.0.0.1:8000:8000 \
    -v ultron-data:/data \
    -v "$PWD/api-key:/run/secrets/ultron-api-key:ro" \
    -e ULTRON_SERVER_API_KEY_FILE=/run/secrets/ultron-api-key \
    ultron-server
```

The image runs as uid 10001, has no shell-capable user, ships a `/healthz`
healthcheck and never bakes a key in. Compose (`docker-compose.yml`) adds
`read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, a 45 s stop grace
period and an optional Caddy profile for automatic HTTPS:

```bash
cp port/deploy/server/ultron.env.example .env   # set ULTRON_DOMAIN
docker compose -f port/deploy/server/docker-compose.yml --profile proxy up -d
```

A key mounted as a Docker secret is a file, so pass the *file* variable; the
inline `ULTRON_SERVER_API_KEY` would show up in `docker inspect`.

## 7. What the hardening layer adds

Added around the real FastAPI app, without forking it:

| layer | behaviour |
| --- | --- |
| bind policy | refuses keyless/TLS-less public binds before a socket is opened |
| API key | 256-bit, 0600 file, fingerprint-only logging, constant-time compare |
| TLS / proxy | direct TLS or trusted-proxy mode; `X-Forwarded-*` only from trusted peers |
| rate limit | token bucket per API key (else per IP), 429 + `Retry-After` |
| body limit | `Content-Length` rejected early, streamed uploads cut off mid-body (413) |
| security headers | CSP, HSTS over TLS, `X-Frame-Options: DENY`, `nosniff`, restrictive `Permissions-Policy` |
| request ids | `X-Request-ID` generated or propagated, one access log line per request |
| static UI | hashed assets cached forever, `index.html` never cached, SPA deep links work |
| docs | `/docs`, `/redoc`, `/openapi.json` hidden unless `--enable-docs` |

Upstream's own security middleware already sets a baseline `Content-Security-Policy`
and HSTS; the port only fills headers that are missing rather than overwriting
them, so a header that appears in a response is at least as strict as upstream's
choice for the UI it was built with. `nginx.conf` and the `Caddyfile` set the
same names again at the edge (`always`), which is what a client actually sees.

Rate limits are per worker process. With `--workers 2` each worker gets its own
budget; `nginx.conf` carries a shared `limit_req` zone for a real global limit.
Static assets bypass the limiter entirely so a cache-busting reload can never
429 the UI into a blank page.

## 8. Headless: what reports itself unavailable

The port activates its own platform backends at startup
(`ultron_unix.activation`), so on a server without X11, Wayland or a desktop
portal the following are visible but unavailable, with a reason, instead of
raising:

| feature | headless behaviour |
| --- | --- |
| screenshots / OCR | unavailable without a display; `read_text` reports the missing backend |
| window management | no window manager: operations report "no display" |
| clipboard | unavailable without a session bus |
| app launching | `xdg-open` absent: reports the missing handler |
| tray icon, orb, HUD, Pilot mode, global hotkeys | desktop-only modules; not imported |
| desktop notifications | no notification daemon: logged, not raised |

`GET /api/platform` returns this matrix, so a client can hide those controls
rather than show a button that fails. `ultron-unix doctor --json` prints the same
information locally.

Everything else is intact: file tools, shell, HTTP tools, browser automation,
MCP servers, memory, agent scheduling, channels and WebSocket streaming.

## 9. Clients

```bash
KEY=$(sudo cat /etc/ultron/ultron/api-key)

curl -fsS -H "Authorization: Bearer $KEY" https://ultron.example.com/api/platform
curl -fsS -H "Authorization: Bearer $KEY" https://ultron.example.com/readyz -o /dev/null -w '%{http_code}\n'
```

The web UI asks for the key once and keeps it in local storage. For WebSocket
clients the key goes in the `Authorization` header, or — for a browser, which
cannot set headers on a socket — in the subprotocol
`ultron.auth.v1, openjarvis.key.b64url.<base64url-of-key>`. It is never accepted
as a query parameter, because query strings end up in proxy logs, browser
history and referrers.

## 10. Operations

**Upgrade**

```bash
cd /opt/ultron && git pull
.venv/bin/pip install -e ./port[server]
(cd frontend && npm ci && npm run build)
sudo systemctl restart ultron-server
```

**Rotate the key** (clients see 401 until they get the new one)

```bash
sudo /opt/ultron/.venv/bin/ultron-unix server key --write --force
sudo systemctl restart ultron-server
```

**Troubleshooting**

| symptom | look at |
| --- | --- |
| 401 on every call | key file mode ≠ 0600, or the client sends `?api_key=` |
| 403 "Host not allowed" | `--trust-proxy` missing while a proxy is in front, or the proxy address is not in `--trusted-proxies` |
| 429 after a restart | `rate_limit_rps` too low for the UI's burst of `/api/*` calls |
| 413 on a screenshot upload | `max_body_mb` and `client_max_body_size` must match |
| WebSocket closes after 60 s | proxy missing the `Upgrade`/`Connection` headers or `proxy_read_timeout` |
| `/readyz` 503 | `checks.state_dir` / `checks.api_key` in the body |
| unit restart loop | `journalctl -u ultron-server -n 50`; usually a busy port or a missing cert |
| server "expired" (was up, now unreachable) | `supervisor:` lines in the log say which half failed — `exited with code N` or `stopped answering http://…/healthz` |
| restarts every 30 s with no crash | the health poll is failing: `curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/healthz` |
| UI shows "not built" | `frontend_dir` points at nothing: rebuild or set `ULTRON_SERVER_FRONTEND_DIR` |

**Security checklist before opening the port**

1. `ultron-unix server check` is green.
2. The key file is 0600 and the env file is 0640 `root:ultron`.
3. TLS is terminated by nginx/Caddy, or by `--tls-cert`; `curl -I` shows HSTS.
4. `--trust-proxy` is set **only** when a proxy is really in front, and
   `--trusted-proxies` lists that proxy (otherwise every request is 403).
5. `/docs` returns 404.
6. `systemctl show ultron-server -p Environment` does not print the key.
7. `systemctl show ultron-server -p Restart` prints `Restart=always`, and
   `systemctl show ultron-server -p ExecStart` shows `--restart always`.
7. The proxy access log does not contain keys (they are headers, never query strings).
