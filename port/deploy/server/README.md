# Server deployment artifacts

Everything needed to run the ported Ultron headless, behind TLS, as a service.
The operator guide is [`docs/server.md`](../../docs/server.md); this directory is
the copy-paste layer.

| file | what it is |
| --- | --- |
| `install-server.sh` | one-shot installer: user, venv, `/etc/ultron`, key, unit, nginx site. `--dry-run` first |
| `uninstall-server.sh` | stops and removes the unit and site; `--purge` also deletes state and the key |
| `ultron-server.service` | systemd unit, hardened, binds loopback, `ExecStartPre=server check` |
| `ultron.env.example` | `/etc/ultron/server.env` template; points at the key *file*, never inline |
| `nginx.conf` | TLS termination, HTTP/2, WebSocket upgrade, `limit_req`, streaming timeouts |
| `Caddyfile` | the same job with automatic certificates and HTTP/3 |
| `Dockerfile` | multi-stage build (Vite UI + Python), non-root uid 10001, `/healthz` healthcheck |
| `docker-compose.yml` | read-only container, dropped capabilities, secret mount, optional Caddy profile |

## Three ways to deploy

**Bare VPS with systemd + nginx (recommended)**

```bash
git clone https://github.com/daks6036-cpu/OpenUltron /opt/ultron
sudo /opt/ultron/port/deploy/server/install-server.sh --domain ultron.example.com
sudo certbot --nginx -d ultron.example.com
```

**Containers with automatic HTTPS**

```bash
cd /opt/ultron/port/deploy/server
cp ultron.env.example .env          # set ULTRON_DOMAIN
mkdir -p secrets
/opt/ultron/.venv/bin/ultron-unix server key --write
install -m 600 api-key secrets/ultron-api-key
docker compose --profile proxy up -d
```

**Direct TLS, no proxy**

```bash
ultron-unix server run --host 0.0.0.0 \
  --tls-cert /etc/ssl/ultron/fullchain.pem --tls-key /etc/ssl/ultron/privkey.pem
```

## Non-negotiables

* The key file is 0600 and owned by the service user. The server refuses a
  group- or world-readable key.
* The app binds `127.0.0.1` when a proxy terminates TLS; `--trust-proxy` is what
  turns `X-Forwarded-Proto`/`X-Forwarded-For` into facts, and only from
  `ULTRON_SERVER_TRUSTED_PROXIES`.
* `--trust-proxy` plus `ULTRON_SERVER_TRUSTED_PROXIES` are a pair: the first
  makes forwarded headers meaningful, the second decides which peers may send
  them. With neither, upstream's first-party guard answers 403 "Host not allowed"
  for anything arriving through a proxy.
* `/healthz` for liveness, `/readyz` for readiness. Neither needs the key and
  neither touches the model.
* Nothing secret in the environment file, the unit, the image or a URL: keys go
  in an `Authorization` header or the `ultron.auth.v1` WebSocket subprotocol.

## Verify a deployment

```bash
curl -fsS http://127.0.0.1:8000/healthz                  # liveness
curl -fsS http://127.0.0.1:8000/readyz | jq              # readiness detail
curl -sI https://ultron.example.com | grep -i strict     # HSTS present
curl -s -o /dev/null -w '%{http_code}\n' https://ultron.example.com/docs   # 404
curl -fsS -H "Authorization: Bearer $KEY" \
     https://ultron.example.com/api/platform | jq .capabilities
```

## Keeping the server up

Two artifacts, one for each way a server goes away:

| artifact | covers |
| --- | --- |
| `ultron-server.service` (`Restart=always`) | the process died: crash, OOM kill, reboot |
| `com.openultron.server.plist` (`KeepAlive`) | the same, on macOS under launchd |
| `--restart always` on `server run` | no service manager, and the *socket* died while the process stayed alive (health poll on `/healthz`) |

```bash
# macOS: install the LaunchAgent (paths in the plist assume /opt/ultron)
sudo cp com.openultron.server.plist /Library/LaunchDaemons/
sudo chown root:wheel /Library/LaunchDaemons/com.openultron.server.plist
sudo launchctl bootstrap system /Library/LaunchDaemons/com.openultron.server.plist
```
