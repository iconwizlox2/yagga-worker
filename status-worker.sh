#!/usr/bin/env bash
# Show whether the Yagga FX worker is running, and the last few log lines.
set -u
LABEL="com.yagga.worker"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/worker"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

echo "Background agent : $([ -f "$PLIST" ] && echo installed || echo "not installed")"
if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
  pid=$(launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | awk '/^\tpid = /{print $3}')
  echo "Agent state      : loaded${pid:+ (pid $pid)}"
else
  echo "Agent state      : not loaded"
fi
if pgrep -f "$DIR/worker.py" >/dev/null 2>&1; then
  echo "Process          : running (pid $(pgrep -f "$DIR/worker.py" | tr '\n' ' '))"
else
  echo "Process          : not running"
fi
echo "Paired           : $([ -f "$DIR/worker_token.json" ] && echo yes || echo no)"
echo "Background marker: $([ -f "$DIR/.background_installed" ] && echo present || echo absent)"
echo
echo "--- last 12 log lines ---"
tail -n 12 "$DIR/logs/worker.log" 2>/dev/null || echo "(no log yet)"
