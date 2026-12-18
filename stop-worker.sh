#!/usr/bin/env bash
# Stop the Yagga FX worker (macOS). Leaves the agent installed so it can be
# started again; use uninstall-worker.sh to remove it entirely.
set -u
LABEL="com.yagga.worker"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/worker"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ -f "$PLIST" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || launchctl unload "$PLIST" 2>/dev/null
  echo "✓ Background agent stopped."
fi
if [ -f "$DIR/logs/worker.pid" ]; then
  kill "$(cat "$DIR/logs/worker.pid")" 2>/dev/null && echo "✓ Foreground worker stopped."
  rm -f "$DIR/logs/worker.pid"
fi
pkill -f "$DIR/worker.py" 2>/dev/null && echo "✓ Any stray worker process stopped."
exit 0
