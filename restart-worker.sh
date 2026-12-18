#!/usr/bin/env bash
# Restart the Yagga FX worker (macOS). Run this after granting Screen Recording.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$HERE/stop-worker.sh" >/dev/null 2>&1 || true
sleep 1
bash "$HERE/start-worker.sh"
