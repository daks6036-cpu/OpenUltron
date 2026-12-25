#!/usr/bin/env bash
# Remove Ultron's autostart entry, user service and LaunchAgent.
# The Python package is left alone; remove it with:
#   python3 -m pip uninstall ultron-unix
set -euo pipefail

DRY=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
  esac
done
run() { if [ "$DRY" -eq 1 ]; then printf '  would run: %s\n' "$*"; else "$@"; fi; }

CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"

say() { printf '\033[1m%s\033[0m\n' "$*"; }

if [ "$(uname -s)" = "Darwin" ]; then
  TARGET="$HOME/Library/LaunchAgents/com.openultron.ultron.plist"
  if [ -f "$TARGET" ]; then
    say "Removing LaunchAgent"
    run launchctl bootout "gui/$(id -u)/com.openultron.ultron" || true
    run rm -f "$TARGET"
  fi
else
  if [ -f "$CONFIG_HOME/systemd/user/ultron.service" ]; then
    say "Removing systemd --user unit"
    run systemctl --user disable --now ultron.service || true
    run rm -f "$CONFIG_HOME/systemd/user/ultron.service"
    run systemctl --user daemon-reload || true
  fi
  if [ -f "$CONFIG_HOME/autostart/ultron.desktop" ]; then
    say "Removing XDG autostart entry"
    run rm -f "$CONFIG_HOME/autostart/ultron.desktop"
  fi
fi

say "Done. Configuration stays in place; delete it with:"
echo "  rm -rf ${XDG_CONFIG_HOME:-$HOME/.config}/ultron"
