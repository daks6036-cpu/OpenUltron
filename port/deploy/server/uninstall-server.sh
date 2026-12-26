#!/usr/bin/env bash
# Remove the Ultron server: stop the unit, drop the site, keep state by default.
#
#   sudo uninstall-server.sh --dry-run
#   sudo uninstall-server.sh --purge     # also delete /var/lib/ultron
set -euo pipefail

SERVICE_NAME=ultron-server
CONFIG_DIR=/etc/ultron
STATE_DIR=/var/lib/ultron
PURGE=0
DRY_RUN=0

while [ $# -gt 0 ]; do
    case "$1" in
        --purge) PURGE=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help)
            echo "Usage: uninstall-server.sh [--purge] [--dry-run]"
            exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

run() {
    if [ "$DRY_RUN" -eq 1 ]; then printf '  would run: %s\n' "$*"; else
        printf '  + %s\n' "$*"; "$@"; fi
}

if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
    echo "uninstall-server.sh needs root (or --dry-run)" >&2
    exit 1
fi

run systemctl disable --now "$SERVICE_NAME" || true
run rm -f "/etc/systemd/system/$SERVICE_NAME.service"
run systemctl daemon-reload || true
run rm -f /etc/nginx/sites-enabled/ultron /etc/nginx/sites-available/ultron
PURGE_STATE=0
if [ "$PURGE" -eq 1 ]; then PURGE_STATE=1; fi
if [ "$PURGE_STATE" -eq 1 ]; then
    echo "  removing $STATE_DIR and $CONFIG_DIR (including the API key)"
    run rm -rf "$STATE_DIR" "$CONFIG_DIR"
else
    echo "  kept $STATE_DIR and $CONFIG_DIR (contains the API key); delete with --purge"
fi
