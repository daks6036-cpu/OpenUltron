#!/usr/bin/env bash
# Install the Linux/macOS platform layer and its autostart entry.
#
#   ./install.sh                 XDG autostart (Linux) / LaunchAgent (macOS)
#   ./install.sh --systemd       systemd --user unit instead (Linux)
#   ./install.sh --no-autostart  only install the Python package
#   ./install.sh --dry-run       print what would happen
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PORT_DIR="$(cd -- "$HERE/.." && pwd)"
MODE="autostart"
AUTOSTART=1
DRY=0
PYTHON="${PYTHON:-python3}"

for arg in "$@"; do
  case "$arg" in
    --systemd) MODE="systemd" ;;
    --launchd) MODE="launchd" ;;
    --no-autostart) AUTOSTART=0 ;;
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

run() {
  if [ "$DRY" -eq 1 ]; then printf '  would run: %s\n' "$*"; else "$@"; fi
}

say() { printf '\033[1m%s\033[0m\n' "$*"; }

say "1/4  Checking Python"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "  $PYTHON not found. Install Python 3.11+ first." >&2
  exit 1
fi
"$PYTHON" - <<'PY'
import sys
if sys.version_info < (3, 11):
    sys.exit(f"  Python 3.11+ required, found {sys.version.split()[0]}")
print(f"  {sys.version.split()[0]}")
PY

say "2/4  Installing the ultron-unix package"
run "$PYTHON" -m pip install --user -e "$PORT_DIR"

say "3/4  Checking the desktop session"
if [ -x "$(command -v ultron-unix-doctor 2>/dev/null || true)" ]; then
  run ultron-unix-doctor || true
else
  run "$PYTHON" -m ultron_unix.doctor || true
fi

EXEC="$(command -v ultron-unix 2>/dev/null || true)"
if [ -z "$EXEC" ]; then
  EXEC="$PYTHON -m ultron_unix.entry"
fi

if [ "$AUTOSTART" -eq 0 ]; then
  say "4/4  Skipping autostart (--no-autostart)"
  exit 0
fi

OS="$(uname -s)"
if [ "$OS" = "Darwin" ]; then
  say "4/4  Installing the LaunchAgent"
  AGENT_DIR="$HOME/Library/LaunchAgents"
  LOG_DIR="$HOME/Library/Logs/ultron"
  TARGET="$AGENT_DIR/com.openultron.ultron.plist"
  run mkdir -p "$AGENT_DIR" "$LOG_DIR"
  if [ "$DRY" -eq 1 ]; then
    echo "  would write $TARGET"
  else
    sed -e "s|@EXEC@|$EXEC|g" -e "s|@LOGDIR@|$LOG_DIR|g" \
      "$HERE/com.openultron.ultron.plist" > "$TARGET"
    launchctl bootout "gui/$(id -u)/com.openultron.ultron" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$TARGET"
  fi
  echo "  Start now with: launchctl kickstart -k gui/$(id -u)/com.openultron.ultron"
  echo "  Logs: $LOG_DIR"
  exit 0
fi

CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
if [ "$MODE" = "systemd" ]; then
  say "4/4  Installing the systemd --user unit"
  UNIT_DIR="$CONFIG_HOME/systemd/user"
  run mkdir -p "$UNIT_DIR"
  if [ "$DRY" -eq 1 ]; then
    echo "  would write $UNIT_DIR/ultron.service"
  else
    sed -e "s|@EXEC@|$EXEC|g" "$HERE/ultron.service" > "$UNIT_DIR/ultron.service"
    systemctl --user daemon-reload || true
    systemctl --user enable --now ultron.service || true
  fi
  echo "  Status: systemctl --user status ultron"
  echo "  Logs:   journalctl --user -u ultron -f"
else
  say "4/4  Installing the XDG autostart entry"
  ENTRY_DIR="$CONFIG_HOME/autostart"
  run mkdir -p "$ENTRY_DIR"
  if [ "$DRY" -eq 1 ]; then
    echo "  would write $ENTRY_DIR/ultron.desktop"
  else
    sed -e "s|@EXEC@|$EXEC|g" "$HERE/ultron.desktop" > "$ENTRY_DIR/ultron.desktop"
  fi
  echo "  Ultron will start with your next login."
  echo "  Start it now with: $EXEC"
fi
