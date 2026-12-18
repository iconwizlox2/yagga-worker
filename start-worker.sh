#!/usr/bin/env bash
# Start the Yagga FX worker (macOS). Uses the launchd agent when installed,
# otherwise runs it in the background and writes the pid to worker/logs.
set -u
LABEL="com.yagga.worker"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/worker"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ -f "$PLIST" ]; then
  launchctl kickstart -k "gui/$(id -u)/$LABEL" 2>/dev/null \
    || launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null \
    || launchctl load -w "$PLIST" 2>/dev/null
  echo "✓ Worker started via the background agent."
  exit 0
fi

[ -x "$DIR/.venv/bin/python" ] || { echo "✗ Not installed. Run: bash install-yagga-worker-macos.sh" >&2; exit 1; }
mkdir -p "$DIR/logs"
nohup "$DIR/.venv/bin/python" "$DIR/worker.py" >>"$DIR/logs/worker.log" 2>>"$DIR/logs/worker.err.log" &
echo $! > "$DIR/logs/worker.pid"
echo "✓ Worker started (pid $(cat "$DIR/logs/worker.pid"))."
