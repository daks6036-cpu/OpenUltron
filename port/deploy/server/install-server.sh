#!/usr/bin/env bash
# Install Ultron as a hardened server on a Linux host (systemd + reverse proxy).
#
#   sudo port/deploy/server/install-server.sh --domain ultron.example.com
#   sudo port/deploy/server/install-server.sh --dry-run        # show, do nothing
#
# The script is idempotent: re-running it upgrades the code in place, keeps the
# existing API key, and restarts the unit. It never writes the key into the
# environment file or into systemd's unit.
set -euo pipefail

PREFIX=/opt/ultron
CONFIG_DIR=/etc/ultron
STATE_DIR=/var/lib/ultron
SERVICE_USER=ultron
SERVICE_NAME=ultron-server
DOMAIN=""
DRY_RUN=0
SKIP_FRONTEND=0
SKIP_NGINX=0

usage() {
    cat <<'USAGE'
Usage: install-server.sh [options]

  --domain NAME      public hostname (used for CORS origins and the nginx hint)
  --prefix PATH      install location (default /opt/ultron)
  --user NAME        service user (default ultron)
  --skip-frontend    do not build the web UI (API-only deployment)
  --skip-nginx       do not install the nginx site
  --dry-run          print every action without changing anything
  -h, --help         this text
USAGE
}

while [ $# -gt 0 ]; do
    case "$1" in
        --domain) DOMAIN="${2:?--domain needs a value}"; shift 2 ;;
        --prefix) PREFIX="${2:?--prefix needs a value}"; shift 2 ;;
        --user) SERVICE_USER="${2:?--user needs a value}"; shift 2 ;;
        --skip-frontend) SKIP_FRONTEND=1; shift ;;
        --skip-nginx) SKIP_NGINX=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
SERVICE_SRC="$REPO_ROOT/port/deploy/server/ultron-server.service"
NGINX_SRC="$REPO_ROOT/port/deploy/server/nginx.conf"

run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  would run: %s\n' "$*"
    else
        printf '  + %s\n' "$*"
        "$@"
    fi
}

say() { printf '\n== %s\n' "$*"; }

if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
    echo "install-server.sh needs root (try --dry-run to preview)" >&2
    exit 1
fi

say "checking prerequisites"
PYTHON_BIN="$(command -v python3 || true)"
if [ -z "$PYTHON_BIN" ]; then
    echo "python3 is required" >&2
    exit 1
fi
PY_VERSION="$("$PYTHON_BIN" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
case "$PY_VERSION" in
    3.11|3.12|3.13) echo "  python $PY_VERSION" ;;
    *) echo "python 3.11-3.13 is required, found $PY_VERSION" >&2; exit 1 ;;
esac
for file in "$SERVICE_SRC"; do
    [ -f "$file" ] || { echo "missing $file" >&2; exit 1; }
done

say "creating the service account"
if id "$SERVICE_USER" >/dev/null 2>&1; then
    echo "  user $SERVICE_USER exists"
else
    run useradd --system --home-dir "$STATE_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
fi

say "installing the checkout to $PREFIX"
if [ "$REPO_ROOT" != "$PREFIX" ]; then
    run install -d -m 0755 "$PREFIX"
    if command -v rsync >/dev/null 2>&1; then
        if [ "$DRY_RUN" -eq 1 ]; then
            printf '  would run: rsync -a --delete --exclude .git --exclude node_modules %s/ %s/\n' \
                "$REPO_ROOT" "$PREFIX"
        else
            printf '  + rsync -a --delete (excluding .git, node_modules)\n'
            rsync -a --delete --exclude .git --exclude node_modules \
                "$REPO_ROOT"/ "$PREFIX"/
        fi
    else
        echo "  rsync not found: clone the repository to $PREFIX yourself" >&2
    fi
fi

say "creating the virtualenv"
if [ ! -x "$PREFIX/.venv/bin/python" ]; then
    run "$PYTHON_BIN" -m venv "$PREFIX/.venv"
fi
run "$PREFIX/.venv/bin/pip" install --upgrade pip
run "$PREFIX/.venv/bin/pip" install "$PREFIX"
run "$PREFIX/.venv/bin/pip" install -e "$PREFIX/port[server]"

if [ "$SKIP_FRONTEND" -eq 0 ] && command -v npm >/dev/null 2>&1; then
    say "building the web UI"
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  would run: (cd %s/frontend && npm ci && npm run build)\n' "$PREFIX"
    else
        ( cd "$PREFIX/frontend" && npm ci --no-audit --no-fund && npm run build )
    fi
else
    echo "  web UI skipped (API-only); the server still works"
fi

say "configuring $CONFIG_DIR"
run install -d -m 0755 "$CONFIG_DIR"
run install -d -m 0700 -o "$SERVICE_USER" -g "$SERVICE_USER" "$STATE_DIR"
if [ -f "$CONFIG_DIR/server.toml" ]; then
    echo "  keeping the existing $CONFIG_DIR/server.toml"
else
    run "$PREFIX/.venv/bin/ultron-unix" server init \
        --config "$CONFIG_DIR/server.toml" \
        --host 127.0.0.1 --port 8000
    run chown -R "$SERVICE_USER:$SERVICE_USER" "$CONFIG_DIR/ultron"
fi

# The key stays owner-only for the service user: the application refuses to read
# a group- or world-readable key file, and that check is the point.
KEY_FILE="$CONFIG_DIR/ultron/api-key"
if [ -f "$KEY_FILE" ]; then
    run chown "$SERVICE_USER:$SERVICE_USER" "$KEY_FILE"
    run chmod 0600 "$KEY_FILE"
fi

say "writing the environment file"
ENV_FILE="$CONFIG_DIR/server.env"
if [ -f "$ENV_FILE" ]; then
    echo "  keeping the existing $ENV_FILE"
else
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  would write %s from ultron.env.example (domain: %s)\n' \
            "$ENV_FILE" "${DOMAIN:-unset}"
    else
        sed -e "s|https://ultron.example.com|https://${DOMAIN:-ultron.example.com}|g" \
            -e "s|ULTRON_SERVER_API_KEY_FILE=.*|ULTRON_SERVER_API_KEY_FILE=$KEY_FILE|" \
            "$REPO_ROOT/port/deploy/server/ultron.env.example" > "$ENV_FILE"
        chown root:"$SERVICE_USER" "$ENV_FILE"
        chmod 0640 "$ENV_FILE"
    fi
fi

say "installing the systemd unit"
run install -m 0644 "$SERVICE_SRC" "/etc/systemd/system/$SERVICE_NAME.service"
run systemctl daemon-reload
run systemctl enable --now "$SERVICE_NAME"

if [ "$SKIP_NGINX" -eq 0 ] && [ -d /etc/nginx/sites-available ] && [ -n "$DOMAIN" ]; then
    say "installing the nginx site"
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  would install nginx.conf for %s and stop for a certificate\n' "$DOMAIN"
    else
        sed "s|ultron.example.com|$DOMAIN|g" "$NGINX_SRC" \
            > "/etc/nginx/sites-available/ultron"
        ln -sf /etc/nginx/sites-available/ultron /etc/nginx/sites-enabled/ultron
        if command -v nginx >/dev/null 2>&1; then
            nginx -t && systemctl reload nginx || true
        fi
        echo "  next: certbot --nginx -d $DOMAIN (or paste your own certificate paths)"
    fi
fi

say "verifying"
if [ "$DRY_RUN" -eq 0 ]; then
    sleep 1
    if curl -fsS --max-time 5 http://127.0.0.1:8000/healthz >/dev/null; then
        echo "  /healthz ok"
    else
        echo "  /healthz did not answer yet: journalctl -u $SERVICE_NAME -n 50" >&2
    fi
    if command -v "$PREFIX/.venv/bin/ultron-unix" >/dev/null 2>&1; then
        "$PREFIX/.venv/bin/ultron-unix" server check --config "$CONFIG_DIR/server.toml" || true
    fi
fi

cat <<EOF

Ultron server installed.

  unit      : systemctl status $SERVICE_NAME
  logs      : journalctl -u $SERVICE_NAME -f
  config    : $CONFIG_DIR/server.toml
  api key   : $KEY_FILE  (0600, owned by $SERVICE_USER)
  health    : curl -fsS http://127.0.0.1:8000/healthz

Give clients the key once and keep it out of URLs:

  curl -H "Authorization: Bearer \$(sudo cat $KEY_FILE)" \\
       https://${DOMAIN:-ultron.example.com}/api/platform

If you have not terminated TLS yet, do that before exposing the port; the unit
binds 127.0.0.1 precisely so only the proxy can reach it.
EOF
