"""
config.py
=========

Central configuration for the Yagga FX worker.

The worker holds ONLY a worker token (issued by the website backend during
pairing). It NEVER stores Telegram, TwelveData, or any AI provider keys.
All signal/Telegram work happens on the website backend, not here.

Configuration is loaded from a local `.env` file (via python-dotenv) plus
sensible defaults. Nothing secret should ever be printed or logged from here.
"""

from __future__ import annotations

import os
import socket

try:
    # python-dotenv is a pinned dependency (see requirements.txt).
    from dotenv import load_dotenv
except Exception:  # pragma: no cover - dotenv missing is non-fatal
    def load_dotenv(*_args, **_kwargs):  # type: ignore
        """Fallback no-op if python-dotenv is not installed."""
        return False


# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

# Bump this when the worker behaviour changes. Reported to the backend.
VERSION = "1.0.0"

# Directory this file lives in. Used to resolve the .env / token file so the
# worker behaves the same no matter which working directory it is launched from.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_env() -> None:
    """Load variables from worker/.env if present (never overrides real env)."""
    env_path = os.path.join(BASE_DIR, ".env")
    # override=False means real environment variables win over the file.
    load_dotenv(env_path, override=False)


_load_env()


def _get_str(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip()


def _get_int(name: str, default: int) -> int:
    raw = _get_str(name, "")
    if not raw:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# Public configuration values
# --------------------------------------------------------------------------- #

# The website backend base URL. REQUIRED. All endpoints hang off this.
# Example: https://www.yagga08.com
WEBSITE_URL = _get_str("WEBSITE_URL").rstrip("/")

# A friendly name for this device. Defaults to the machine hostname.
try:
    _default_device_name = socket.gethostname() or "yagga-worker"
except Exception:  # pragma: no cover - hostname lookup should not fail
    _default_device_name = "yagga-worker"

DEVICE_NAME = _get_str("DEVICE_NAME") or _default_device_name

# How often to heartbeat / pull tasks, in seconds.
HEARTBEAT_SECONDS = _get_int("HEARTBEAT_SECONDS", 30)
if HEARTBEAT_SECONDS < 5:
    # Guard against a misconfigured tiny interval hammering the backend.
    HEARTBEAT_SECONDS = 5

# Where the worker token (and paired device info) is stored. Relative names are
# resolved next to this config file so the token stays inside the worker folder.
_token_file_raw = _get_str("TOKEN_FILE") or "worker_token.json"
if os.path.isabs(_token_file_raw):
    TOKEN_FILE = _token_file_raw
else:
    TOKEN_FILE = os.path.join(BASE_DIR, _token_file_raw)

# Network timeouts for HTTP calls (connect, read) in seconds. Kept short so the
# main loop never blocks for long on a dead network.
HTTP_TIMEOUT = (10, 20)

# Local memory (SQLite) lives beside the token file inside the worker folder.
_memory_file_raw = _get_str("MEMORY_FILE") or "worker_memory.sqlite"
if os.path.isabs(_memory_file_raw):
    MEMORY_FILE = _memory_file_raw
else:
    MEMORY_FILE = os.path.join(BASE_DIR, _memory_file_raw)

# How often (seconds) the background loop refreshes each watched market into
# local memory. Kept well above the heartbeat so we never spam the backend.
MONITOR_SECONDS = _get_int("MONITOR_SECONDS", 300)
if MONITOR_SECONDS < 60:
    MONITOR_SECONDS = 60

# Fallback market whitelist. The backend is authoritative and sends the live
# allow-list on every heartbeat; this is only used before the first heartbeat.
ALLOWED_MARKETS = ("XAUUSD", "BTCUSD", "NAS100")

# Marker file the installer writes when it registers the worker as a Windows
# background task. Only used to report backgroundInstalled=true to the dashboard.
BACKGROUND_MARKER = os.path.join(BASE_DIR, ".background_installed")


def is_background_installed() -> bool:
    """True if the installer registered this worker as a background task."""
    try:
        return os.path.isfile(BACKGROUND_MARKER)
    except Exception:
        return False


def require_website_url() -> str:
    """Return WEBSITE_URL or raise a clear error if it is missing.

    Callers that absolutely need the URL (pairing, heartbeat) use this so the
    failure message is obvious instead of a confusing empty-URL request.
    """
    if not WEBSITE_URL:
        raise RuntimeError(
            "WEBSITE_URL is not set. Create worker/.env from .env.example and "
            "set WEBSITE_URL=https://www.yagga08.com"
        )
    return WEBSITE_URL


def summary() -> dict:
    """Return a non-secret summary of the current config (safe to log)."""
    return {
        "version": VERSION,
        "websiteUrl": WEBSITE_URL or "(unset)",
        "deviceName": DEVICE_NAME,
        "heartbeatSeconds": HEARTBEAT_SECONDS,
        "monitorSeconds": MONITOR_SECONDS,
        "tokenFile": TOKEN_FILE,
        "memoryFile": MEMORY_FILE,
        "backgroundInstalled": is_background_installed(),
    }
