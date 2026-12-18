#!/usr/bin/env bash
#
# Installer for the Yagga FX worker (macOS).
#
# Safe and idempotent. This script:
#   * Checks that python3 is installed, and prints where to get it if not.
#   * Uses the local worker/ folder if present; otherwise clones the PUBLIC
#     worker repo and uses the worker/ inside it.
#   * Creates a virtual environment in worker/.venv and installs the pinned
#     dependencies from requirements.txt (nothing else). pygetwindow is
#     installed best-effort: it has no macOS build, and the worker already
#     treats it as optional.
#   * Prompts for WEBSITE_URL (default https://www.yagga08.com) and a pairing
#     code, writes worker/.env, and runs pairing (python pair.py).
#   * Offers to install a launchd LaunchAgent so the worker starts at login and
#     restarts if it ever stops (asks first).
#
# The worker token is NEVER echoed by this script.
#
# Run with:
#     bash install-yagga-worker-macos.sh
#
set -u

REPO_URL="${REPO_URL:-https://github.com/iconwizlox2/yagga-worker.git}"
TARGET_DIR="${TARGET_DIR:-$HOME/yagga-worker}"
LABEL="com.yagga.worker"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DEFAULT_URL="https://www.yagga08.com"

info()  { printf '\033[36m•\033[0m %s\n' "$1"; }
ok()    { printf '\033[32m✓\033[0m %s\n' "$1"; }
warn()  { printf '\033[33m!\033[0m %s\n' "$1"; }
fail()  { printf '\033[31m✗\033[0m %s\n' "$1" >&2; }

# --------------------------------------------------------------------------- #
# 1. Python
# --------------------------------------------------------------------------- #
PYTHON=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
      PYTHON="$(command -v "$candidate")"
      break
    fi
  fi
done
if [ -z "$PYTHON" ]; then
  fail "Python 3.9 or newer was not found."
  info "Install it with:  brew install python"
  info "or download from: https://www.python.org/downloads/macos/"
  exit 1
fi
ok "Using Python: $PYTHON ($("$PYTHON" -c 'import sys;print(sys.version.split()[0])'))"

# --------------------------------------------------------------------------- #
# 2. Locate the worker folder
# --------------------------------------------------------------------------- #
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/worker/worker.py" ]; then
  WORKER_DIR="$SCRIPT_DIR/worker"
  ok "Using the worker folder next to this script"
elif [ -f "$TARGET_DIR/worker/worker.py" ]; then
  WORKER_DIR="$TARGET_DIR/worker"
  ok "Worker already present at $TARGET_DIR"
else
  if ! command -v git >/dev/null 2>&1; then
    fail "git is not installed, and no local worker/ folder was found."
    info "Install git with:  xcode-select --install"
    exit 1
  fi
  info "Cloning $REPO_URL into $TARGET_DIR ..."
  git clone --quiet "$REPO_URL" "$TARGET_DIR" || { fail "Clone failed."; exit 1; }
  WORKER_DIR="$TARGET_DIR/worker"
fi
[ -f "$WORKER_DIR/worker.py" ] || { fail "Could not find worker/worker.py."; exit 1; }
info "Worker folder: $WORKER_DIR"

# --------------------------------------------------------------------------- #
# 3. Virtual environment + pinned dependencies
# --------------------------------------------------------------------------- #
VENV="$WORKER_DIR/.venv"
VPY="$VENV/bin/python"
if [ ! -x "$VPY" ]; then
  info "Creating virtual environment ..."
  "$PYTHON" -m venv "$VENV" || { fail "Could not create the virtual environment."; exit 1; }
fi
"$VPY" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true

# pygetwindow has no macOS build. The worker imports it lazily and reports
# "not available on this platform", so install the rest and let it be absent.
info "Installing dependencies (this can take a minute) ..."
REQ_TMP="$(mktemp -t yagga-req)"
grep -viE '^[[:space:]]*pygetwindow' "$WORKER_DIR/requirements.txt" > "$REQ_TMP"
if ! "$VPY" -m pip install --quiet -r "$REQ_TMP"; then
  rm -f "$REQ_TMP"; fail "Dependency install failed."; exit 1
fi
rm -f "$REQ_TMP"
"$VPY" -m pip install --quiet pygetwindow >/dev/null 2>&1 \
  && ok "Dependencies installed (window titles available)" \
  || ok "Dependencies installed (pygetwindow unavailable on macOS, which is expected)"

# --------------------------------------------------------------------------- #
# 4. Configuration + pairing
# --------------------------------------------------------------------------- #
ENV_FILE="$WORKER_DIR/.env"
if [ -f "$ENV_FILE" ] && grep -q '^WEBSITE_URL=' "$ENV_FILE" 2>/dev/null; then
  ok "Existing configuration kept ($ENV_FILE)"
else
  printf 'Website URL [%s]: ' "$DEFAULT_URL"
  read -r website_url || true
  [ -z "${website_url:-}" ] && website_url="$DEFAULT_URL"
  printf 'WEBSITE_URL=%s\n' "$website_url" > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  ok "Wrote configuration (WEBSITE_URL=$website_url)"
fi

if [ -f "$WORKER_DIR/worker_token.json" ]; then
  ok "This Mac is already paired"
else
  info "Get a pairing code in Telegram with /connect_worker (it expires in 10 minutes)."
  ( cd "$WORKER_DIR" && "$VPY" pair.py ) || { fail "Pairing failed. Re-run this script with a fresh code."; exit 1; }
fi

# --------------------------------------------------------------------------- #
# 5. Background install (launchd), asked for, not assumed
# --------------------------------------------------------------------------- #
printf 'Start the worker automatically at login? [Y/n]: '
read -r reply || true
case "${reply:-Y}" in
  [Nn]*)
    warn "Skipped. Start it by hand with:  bash start-worker.sh"
    ;;
  *)
    mkdir -p "$HOME/Library/LaunchAgents" "$WORKER_DIR/logs"
    cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$VPY</string>
    <string>$WORKER_DIR/worker.py</string>
  </array>
  <key>WorkingDirectory</key><string>$WORKER_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$WORKER_DIR/logs/worker.log</string>
  <key>StandardErrorPath</key><string>$WORKER_DIR/logs/worker.err.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
PLIST_EOF
    # Replace any previous registration, then start.
    launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
    if launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null; then
      ok "Background agent installed and started (restarts automatically)."
    elif launchctl load -w "$PLIST" 2>/dev/null; then
      ok "Background agent installed and started (restarts automatically)."
    else
      fail "Could not register the background agent. Start it by hand: bash start-worker.sh"
    fi
    printf '%s %s\n' "$(date +%Y-%m-%dT%H:%M:%S)" "$LABEL" > "$WORKER_DIR/.background_installed"
    ;;
esac

# --------------------------------------------------------------------------- #
# 6. macOS permissions: the step people miss
# --------------------------------------------------------------------------- #
cat <<'NOTE'

────────────────────────────────────────────────────────────────────
Screen Recording permission is required for chart screenshots.

macOS will not let any program capture the screen until you allow it.
Without this, screenshots come back blank or fail.

  System Settings → Privacy & Security → Screen Recording
  → turn ON the entry for Python (or add the python in worker/.venv/bin)

Grant it, then run:  bash restart-worker.sh
────────────────────────────────────────────────────────────────────
NOTE

ok "Install complete. Check it from Telegram with /worker_status"
