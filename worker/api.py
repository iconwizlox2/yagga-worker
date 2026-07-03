"""
api.py
======

Thin HTTP client for the four Yagga worker backend endpoints:

    POST /api/worker/pair            (no auth; returns the worker token)
    POST /api/worker/heartbeat       (Bearer; heartbeat + pull tasks)
    POST /api/worker/tasks/result    (Bearer; report task outcome)
    POST /api/worker/logs            (Bearer; forward important log lines)

Design rules:
  * This module NEVER raises to the caller. Every function returns a dict.
    On any failure it returns {"ok": False, "error": "<message>"} so the main
    loop can keep running through network outages and bad responses.
  * The worker token is read from the token file and sent as a Bearer header.
    It is NEVER logged, printed, or returned in error messages.
  * Timeouts are short (see config.HTTP_TIMEOUT) so a dead network cannot hang
    the worker loop.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

try:
    import requests
except Exception:  # pragma: no cover - requests is a pinned dependency
    requests = None  # type: ignore

from config import HTTP_TIMEOUT, TOKEN_FILE, require_website_url


# --------------------------------------------------------------------------- #
# Token file helpers
# --------------------------------------------------------------------------- #

def load_token_data() -> Dict[str, Any]:
    """Return the saved token data dict, or {} if not paired / unreadable.

    Expected shape (written by pair.py):
        {"workerToken": "...", "deviceId": "...", "websiteUrl": "..."}
    """
    try:
        if not os.path.exists(TOKEN_FILE):
            return {}
        with open(TOKEN_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
        return {}
    except Exception:
        # A corrupt token file should not crash anything; treat as unpaired.
        return {}


def get_token() -> Optional[str]:
    """Return the stored worker token string, or None if not present."""
    data = load_token_data()
    token = data.get("workerToken")
    if isinstance(token, str) and token:
        return token
    return None


def is_paired() -> bool:
    """True if a worker token exists on disk."""
    return get_token() is not None


def save_token_data(worker_token: str, device_id: str, website_url: str) -> bool:
    """Persist token data to TOKEN_FILE with restrictive permissions.

    Returns True on success, False on failure. The token value itself is never
    logged by this function.
    """
    payload = {
        "workerToken": worker_token,
        "deviceId": device_id,
        "websiteUrl": website_url.rstrip("/"),
    }
    try:
        # Write atomically-ish, then lock down permissions to owner-only.
        with open(TOKEN_FILE, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        try:
            # 0o600 = read/write for owner only. No-op / best effort on Windows.
            os.chmod(TOKEN_FILE, 0o600)
        except Exception:
            pass
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Internal request helper
# --------------------------------------------------------------------------- #

def _base_url() -> str:
    """Prefer the URL saved at pairing time; fall back to config/env."""
    data = load_token_data()
    saved = data.get("websiteUrl")
    if isinstance(saved, str) and saved:
        return saved.rstrip("/")
    return require_website_url()


def _post(
    path: str,
    body: Dict[str, Any],
    *,
    auth: bool = True,
) -> Dict[str, Any]:
    """POST JSON to `path`, returning a dict. Never raises.

    On network / decode / non-2xx errors returns {"ok": False, "error": ...}.
    On HTTP 401 the returned dict includes {"status": 401} so the caller can
    treat token-invalid specially without crashing.
    """
    if requests is None:
        return {"ok": False, "error": "requests library not installed"}

    try:
        url = _base_url().rstrip("/") + path
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if auth:
        token = get_token()
        if not token:
            return {"ok": False, "error": "not paired (no worker token)"}
        headers["Authorization"] = "Bearer " + token

    try:
        resp = requests.post(
            url,
            data=json.dumps(body),
            headers=headers,
            timeout=HTTP_TIMEOUT,
        )
    except Exception as exc:
        # Network error, DNS failure, timeout, etc. Keep the message generic
        # and secret-free.
        return {"ok": False, "error": "request failed: {}".format(type(exc).__name__)}

    # Try to decode JSON; fall back to a status-based error.
    parsed: Dict[str, Any]
    try:
        parsed = resp.json()
        if not isinstance(parsed, dict):
            parsed = {"ok": False, "error": "unexpected response shape"}
    except Exception:
        parsed = {"ok": False, "error": "non-JSON response (HTTP {})".format(resp.status_code)}

    # Surface the HTTP status so callers can special-case 401 (token revoked).
    parsed.setdefault("status", resp.status_code)

    if resp.status_code == 401:
        parsed["ok"] = False
        parsed.setdefault("error", "unauthorized (token invalid or revoked)")
    elif resp.status_code >= 400 and "ok" not in parsed:
        parsed["ok"] = False
        parsed.setdefault("error", "HTTP {}".format(resp.status_code))

    return parsed


# --------------------------------------------------------------------------- #
# Public endpoint wrappers
# --------------------------------------------------------------------------- #

def pair(code: str, device_name: str, version: str, website_url: str) -> Dict[str, Any]:
    """POST /api/worker/pair. No auth. Returns the backend dict.

    On success: {"ok": True, "workerToken": "...", "deviceId": "..."}
    """
    if requests is None:
        return {"ok": False, "error": "requests library not installed"}

    body = {"code": code, "deviceName": device_name, "version": version}
    url = website_url.rstrip("/") + "/api/worker/pair"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}

    try:
        resp = requests.post(
            url,
            data=json.dumps(body),
            headers=headers,
            timeout=HTTP_TIMEOUT,
        )
    except Exception as exc:
        return {"ok": False, "error": "request failed: {}".format(type(exc).__name__)}

    try:
        parsed = resp.json()
        if not isinstance(parsed, dict):
            return {"ok": False, "error": "unexpected response shape"}
    except Exception:
        return {"ok": False, "error": "non-JSON response (HTTP {})".format(resp.status_code)}

    parsed.setdefault("status", resp.status_code)
    if resp.status_code >= 400 and "ok" not in parsed:
        parsed["ok"] = False
        parsed.setdefault("error", "HTTP {}".format(resp.status_code))
    return parsed


def heartbeat(version: str, status: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    """POST /api/worker/heartbeat (Bearer). Returns tasks + commands.

    On success: {"ok": True, "tasks": [...], "commands": {"paused": bool}}
    """
    body = {"version": version, "status": status, "meta": meta}
    return _post("/api/worker/heartbeat", body, auth=True)


def report_result(
    task_id: str,
    status: str,
    result: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    """POST /api/worker/tasks/result (Bearer)."""
    body: Dict[str, Any] = {"taskId": task_id, "status": status}
    body["result"] = result if result is not None else {}
    if error:
        body["error"] = error
    return _post("/api/worker/tasks/result", body, auth=True)


def send_log(level: str, message: str) -> Dict[str, Any]:
    """POST /api/worker/logs (Bearer). Best effort; failures are swallowed.

    `level` should be one of: "info", "warn", "error".
    """
    if level not in ("info", "warn", "error"):
        level = "info"
    body = {"level": level, "message": message}
    return _post("/api/worker/logs", body, auth=True)


def get_market(symbol: str) -> Dict[str, Any]:
    """POST /api/worker/market (Bearer). Ask the backend for a market's live
    price. Twelve Data stays server-side — the worker sends only a symbol and
    never sees any API key. The backend rejects anything outside the whitelist.

    On success: {"ok": True, "market": "BTCUSD", "price": 12345.6,
                 "symbol": "BTC/USD", "at": "...", "source": "twelve_data"}
    On rejection: {"ok": False, "rejected": True, "error": "..."}
    """
    return _post("/api/worker/market", {"symbol": symbol}, auth=True)
