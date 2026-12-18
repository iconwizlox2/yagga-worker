#!/usr/bin/env bash
# Remove the Yagga FX worker background agent (macOS).
# Keeps worker files and the pairing token unless you pass --purge.
set -u
LABEL="com.yagga.worker"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/worker"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || launchctl unload "$PLIST" 2>/dev/null || true
[ -f "$PLIST" ] && rm -f "$PLIST" && echo "✓ Background agent removed."
rm -f "$DIR/.background_installed"
pkill -f "$DIR/worker.py" 2>/dev/null || true

if [ "${1:-}" = "--purge" ]; then
  rm -f "$DIR/worker_token.json" "$DIR/.env" "$DIR/worker_memory.sqlite"
  rm -rf "$DIR/.venv" "$DIR/logs"
  echo "✓ Purged the token, configuration, virtual environment and logs."
  echo "  Revoke this device in Admin → Workers as well."
else
  echo "  Token and configuration kept. Re-run with --purge to remove them."
fi
