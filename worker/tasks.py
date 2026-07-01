"""
tasks.py
========

Task execution for the Yagga FX worker.

Public entry point:

    execute_task(task, state) -> (status, result, error)

where:
    task   = {"id": "...", "type": "...", "payload": {...}}
    state  = a mutable dict holding runtime flags such as:
                 state["paused"]      -> bool
                 state["start_time"]  -> float (epoch, for uptime)
                 state["version"]     -> str
    status = "done" | "failed"
    result = dict (may be empty)
    error  = str | None

Design rules:
  * Optional libraries (mss, Pillow, psutil, pygetwindow) are imported LAZILY
    inside each handler. If a library or a display is unavailable, the handler
    returns ("failed", {}, "<clear reason>") instead of raising. The worker
    must never crash because of a task.
  * Only take a screenshot when a screenshot task explicitly asks for one.
  * No trading, no typing into windows, no blind clicking. The worker only
    observes the desktop and opens the browser for TradingView.
  * Secrets are never touched here.
"""

from __future__ import annotations

import base64
import io
import platform
import time
import webbrowser
from typing import Any, Dict, Optional, Tuple

Result = Tuple[str, Dict[str, Any], Optional[str]]

# Tasks that must still run even while the worker is paused.
ALLOWED_WHILE_PAUSED = {"resume", "restart", "status"}

# Keep the base64 screenshot payload under ~1.5MB. base64 inflates bytes by
# ~4/3, so the raw JPEG budget is roughly 1.5MB * 3/4 ~= 1.1MB.
MAX_SCREENSHOT_B64_BYTES = 1_500_000


def _uptime_sec(state: Dict[str, Any]) -> int:
    start = state.get("start_time")
    if not start:
        return 0
    return int(max(0, time.time() - start))


# --------------------------------------------------------------------------- #
# Screenshot
# --------------------------------------------------------------------------- #

def _grab_primary_screen():
    """Capture the primary screen as an RGB PIL Image.

    Tries mss first (fast, cross-platform), then falls back to Pillow's
    ImageGrab. Raises RuntimeError with a clear message on any failure so the
    caller can convert it to a "failed" result.
    """
    # --- Attempt 1: mss ---
    try:
        import mss  # type: ignore

        with mss.mss() as sct:
            monitors = sct.monitors
            # monitors[0] is the virtual "all monitors" bounding box;
            # monitors[1] is the primary physical monitor.
            monitor = monitors[1] if len(monitors) > 1 else monitors[0]
            raw = sct.grab(monitor)
            try:
                from PIL import Image  # type: ignore

                img = Image.frombytes("RGB", raw.size, raw.rgb)
                return img
            except Exception:
                # mss captured but Pillow is missing: we cannot JPEG-encode
                # without Pillow, so fall through to the ImageGrab attempt.
                raise RuntimeError("Pillow is required to encode screenshots")
    except RuntimeError:
        raise
    except Exception:
        # mss unavailable or failed (often "no display"); try Pillow next.
        pass

    # --- Attempt 2: Pillow ImageGrab ---
    try:
        from PIL import ImageGrab  # type: ignore

        img = ImageGrab.grab()
        if img is None:
            raise RuntimeError("no display")
        return img.convert("RGB")
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError("no display") from exc


def _encode_jpeg_under_budget(img) -> Tuple[str, int, int]:
    """Encode a PIL image to base64 JPEG, downscaling until under the budget.

    Returns (base64_str, width, height). Raises RuntimeError if Pillow missing.
    """
    try:
        from PIL import Image  # noqa: F401  (import guard only)
    except Exception as exc:
        raise RuntimeError("Pillow is required to encode screenshots") from exc

    quality = 70
    work = img
    # Downscale in steps if the encoded payload is too big. We cap iterations
    # so a pathological image can never spin forever.
    for _ in range(8):
        buf = io.BytesIO()
        work.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        b64 = base64.b64encode(data).decode("ascii")
        if len(b64) <= MAX_SCREENSHOT_B64_BYTES:
            return b64, work.width, work.height
        # Too large: shrink to 75% and try again.
        new_w = max(320, int(work.width * 0.75))
        new_h = max(180, int(work.height * 0.75))
        if new_w == work.width and new_h == work.height:
            # Cannot shrink further; drop quality as a last resort.
            quality = max(30, quality - 15)
        try:
            work = work.resize((new_w, new_h))
        except Exception:
            break

    # Final best-effort encode (may still exceed budget but is as small as we
    # could reasonably make it).
    buf = io.BytesIO()
    work.save(buf, format="JPEG", quality=max(30, quality - 15), optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return b64, work.width, work.height


def _task_screenshot(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    try:
        img = _grab_primary_screen()
    except RuntimeError as exc:
        return "failed", {}, str(exc) or "no display"
    except Exception as exc:  # pragma: no cover - defensive
        return "failed", {}, "screenshot error: {}".format(type(exc).__name__)

    try:
        b64, width, height = _encode_jpeg_under_budget(img)
    except RuntimeError as exc:
        return "failed", {}, str(exc)
    except Exception as exc:  # pragma: no cover - defensive
        return "failed", {}, "encode error: {}".format(type(exc).__name__)

    return (
        "done",
        {"screenshotBase64": b64, "width": width, "height": height},
        None,
    )


# --------------------------------------------------------------------------- #
# TradingView: open / check
# --------------------------------------------------------------------------- #

def _task_open_tradingview(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    url = ""
    if isinstance(payload, dict):
        raw_url = payload.get("url")
        symbol = payload.get("symbol")
        if isinstance(raw_url, str) and raw_url.strip():
            url = raw_url.strip()
        elif isinstance(symbol, str) and symbol.strip():
            # Only allow the symbol as a query param; do not build arbitrary URLs.
            safe_symbol = "".join(
                ch for ch in symbol.strip() if ch.isalnum() or ch in (":", "_", "-")
            )
            url = "https://www.tradingview.com/chart/?symbol=" + safe_symbol

    if not url:
        url = "https://www.tradingview.com/chart/"

    try:
        opened = webbrowser.open(url, new=2)
    except Exception as exc:
        return "failed", {"url": url}, "could not open browser: {}".format(type(exc).__name__)

    # webbrowser.open returns False when it could not find a browser to launch.
    if not opened:
        return "failed", {"url": url, "opened": False}, "no browser available"

    return "done", {"opened": True, "url": url}, None


def _list_window_titles() -> Tuple[Optional[list], Optional[str]]:
    """Return (titles, error). titles is a list of visible window titles.

    Uses pygetwindow (works on Windows; also on macOS/Linux with limitations).
    Returns (None, "<reason>") if window enumeration is unavailable.
    """
    try:
        import pygetwindow as gw  # type: ignore
    except Exception:
        return None, "pygetwindow not available on this platform"

    try:
        titles = []
        for w in gw.getAllWindows():
            title = getattr(w, "title", "") or ""
            if title.strip():
                titles.append(title)
        return titles, None
    except Exception as exc:
        return None, "window enumeration failed: {}".format(type(exc).__name__)


def _task_check_tradingview(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    titles, err = _list_window_titles()
    if titles is None:
        return "failed", {}, err

    matching = [t for t in titles if "tradingview" in t.lower()]
    return "done", {"open": len(matching) > 0, "windows": matching}, None


def _task_window_status(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    titles, err = _list_window_titles()
    if titles is None:
        return "failed", {}, err

    active_title = ""
    try:
        import pygetwindow as gw  # type: ignore

        active = gw.getActiveWindow()
        if active is not None:
            active_title = getattr(active, "title", "") or ""
    except Exception:
        # If we cannot determine the foreground window, still return the list.
        active_title = ""

    return "done", {"active": active_title, "windows": titles}, None


# --------------------------------------------------------------------------- #
# Health
# --------------------------------------------------------------------------- #

def _task_health(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    cpu: Any = None
    mem: Any = None
    try:
        import psutil  # type: ignore

        # interval=0.3 gives a short, meaningful CPU sample without blocking long.
        cpu = psutil.cpu_percent(interval=0.3)
        mem = psutil.virtual_memory().percent
    except Exception:
        # psutil missing or failed: report nulls but do not fail the task, so
        # health checks still confirm the worker is alive.
        cpu = None
        mem = None

    result = {
        "cpu": cpu,
        "mem": mem,
        "uptimeSec": _uptime_sec(state),
        "os": platform.platform(),
    }
    return "done", result, None


# --------------------------------------------------------------------------- #
# Lifecycle: restart / pause / resume / status
# --------------------------------------------------------------------------- #

def _task_restart(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    # Signal the main loop to re-exec AFTER the result has been posted. We do
    # not call os.execv here so that api.report_result can run first.
    state["restart_requested"] = True
    return "done", {"restarting": True}, None


def _task_pause(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    state["paused"] = True
    return "done", {"paused": True}, None


def _task_resume(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    state["paused"] = False
    return "done", {"paused": False}, None


def _task_status(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    result = {
        "version": state.get("version", "unknown"),
        "paused": bool(state.get("paused", False)),
        "uptimeSec": _uptime_sec(state),
    }
    return "done", result, None


# --------------------------------------------------------------------------- #
# Composite: open the TradingView chart, let it render, then screenshot it.
# Used to attach a live chart image to a confirmed signal.
# --------------------------------------------------------------------------- #

def _task_tradingview_shot(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    open_status, open_result, open_err = _task_open_tradingview(payload, state)
    if open_status == "failed":
        return "failed", open_result, open_err

    wait = 7
    if isinstance(payload, dict):
        try:
            wait = int(payload.get("wait", 7))
        except (TypeError, ValueError):
            wait = 7
    wait = max(2, min(20, wait))  # let the chart render, but never hang long
    time.sleep(wait)

    shot_status, shot_result, shot_err = _task_screenshot(payload, state)
    if shot_status == "failed":
        return "failed", {"url": open_result.get("url")}, shot_err

    shot_result["url"] = open_result.get("url")
    return "done", shot_result, None


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #

_HANDLERS = {
    "screenshot": _task_screenshot,
    "open_tradingview": _task_open_tradingview,
    "tradingview_shot": _task_tradingview_shot,
    "check_tradingview": _task_check_tradingview,
    "window_status": _task_window_status,
    "health": _task_health,
    "restart": _task_restart,
    "pause": _task_pause,
    "resume": _task_resume,
    "status": _task_status,
}


def execute_task(task: Dict[str, Any], state: Dict[str, Any]) -> Result:
    """Execute a single task and return (status, result, error).

    Guarantees:
      * Never raises. Any unexpected error becomes ("failed", {}, "<reason>").
      * Honours the paused flag: while paused, only resume/restart/status run;
        all other task types return a "failed" result explaining the worker is
        paused (the backend can retry once resumed).
    """
    if not isinstance(task, dict):
        return "failed", {}, "invalid task object"

    task_type = task.get("type")
    if not isinstance(task_type, str) or not task_type:
        return "failed", {}, "missing task type"

    payload = task.get("payload")
    if not isinstance(payload, dict):
        payload = {}

    # Respect the paused flag.
    if state.get("paused") and task_type not in ALLOWED_WHILE_PAUSED:
        return "failed", {}, "worker is paused"

    handler = _HANDLERS.get(task_type)
    if handler is None:
        return "failed", {}, "unknown task type"

    try:
        return handler(payload, state)
    except Exception as exc:  # pragma: no cover - last-resort safety net
        return "failed", {}, "task crashed: {}".format(type(exc).__name__)
