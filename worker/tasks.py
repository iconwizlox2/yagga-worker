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

import api
import markets
import memory as memory_module
import skills

Result = Tuple[str, Dict[str, Any], Optional[str]]

# Tasks that must still run even while the worker is paused. Read-only memory and
# status lookups are safe while paused; monitoring/opening/screenshots are not.
ALLOWED_WHILE_PAUSED = {
    "resume",
    "restart",
    "status",
    "read_local_memory",
    "summarize_recent_memory",
    "check_tradingview_status",
}

# Lazily-opened process-wide local memory (None if it can't be opened).
_MEM = None


def _memory():
    global _MEM
    if _MEM is None:
        try:
            _MEM = memory_module.open_memory()
        except Exception:
            _MEM = None
    return _MEM


def _capture_screenshot() -> Tuple[str, str, int, int]:
    """Grab + encode the primary screen. Returns (b64, fmt, width, height).
    Raises RuntimeError on failure (used by the tradingview_screenshot skill)."""
    rgb, width, height = _grab_primary_rgb()
    return _encode_screenshot(rgb, width, height)


def _resolve_market(payload: Dict[str, Any], state: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Validate the task's market against the live allow-list (sent by the backend
    on each heartbeat). Returns (canonical_market, error_message)."""
    raw = payload.get("market") or payload.get("symbol")
    m = markets.normalize_market(raw)
    allowed = state.get("allowed_markets") or list(markets.CANONICAL_MARKETS)
    if not m or m not in allowed:
        return None, "Rejected unsupported market: {}".format(raw or "(none)")
    return m, None

# Keep the encoded screenshot comfortably under Vercel's request-body limit
# (~4.5MB). JPEG (via Pillow) is tiny; the Pillow-free PNG fallback is larger,
# so it gets its own, higher ceiling and downscales if it exceeds it.
MAX_SCREENSHOT_B64_BYTES = 1_500_000        # JPEG budget (Pillow path)
MAX_SCREENSHOT_PNG_B64_BYTES = 3_500_000    # PNG budget (Pillow-free fallback)


def _uptime_sec(state: Dict[str, Any]) -> int:
    start = state.get("start_time")
    if not start:
        return 0
    return int(max(0, time.time() - start))


# --------------------------------------------------------------------------- #
# Screenshot
# --------------------------------------------------------------------------- #

def _grab_primary_rgb() -> Tuple[bytes, int, int]:
    """Capture the primary screen with mss. Returns (rgb_bytes, width, height).

    Uses ONLY mss — no Pillow — so capture works on any Python version even
    where Pillow has no prebuilt wheel (e.g. brand-new CPython releases).
    Raises RuntimeError with a clear reason on failure so the caller can turn
    it into a "failed" result instead of crashing.
    """
    try:
        import mss  # type: ignore
    except Exception as exc:
        raise RuntimeError("screen capture unavailable (mss not installed)") from exc

    try:
        with mss.mss() as sct:
            monitors = sct.monitors
            # monitors[0] is the virtual "all monitors" bounding box;
            # monitors[1] is the primary physical monitor.
            monitor = monitors[1] if len(monitors) > 1 else monitors[0]
            raw = sct.grab(monitor)
            return bytes(raw.rgb), int(raw.size[0]), int(raw.size[1])
    except Exception as exc:
        # Usually "no display" (locked session / headless).
        raise RuntimeError("no display") from exc


def _downscale_rgb(rgb: bytes, w: int, h: int, nw: int, nh: int) -> bytes:
    """Nearest-neighbour downscale of packed RGB bytes. Pure Python, no deps.

    Only used by the Pillow-free PNG path, and only when a full-resolution PNG
    would exceed the payload budget — so the O(nw*nh) cost is paid rarely.
    """
    out = bytearray(nw * nh * 3)
    # Precompute source-column byte offsets once; reused for every target row.
    xmap = [((tx * w) // nw) * 3 for tx in range(nw)]
    o = 0
    for ty in range(nh):
        base = ((ty * h) // nh) * w * 3
        for sx in xmap:
            si = base + sx
            out[o] = rgb[si]
            out[o + 1] = rgb[si + 1]
            out[o + 2] = rgb[si + 2]
            o += 3
    return bytes(out)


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


def _encode_screenshot(rgb: bytes, width: int, height: int) -> Tuple[str, str, int, int]:
    """Encode a captured screen to base64 under budget.

    Prefers Pillow JPEG (smallest). If Pillow is unavailable, falls back to a
    Pillow-free PNG produced by ``mss.tools.to_png``, downscaling by nearest
    neighbour until it fits the PNG budget. Returns (b64, fmt, width, height).
    Telegram sniffs the image type from the bytes, so JPEG and PNG both work.
    """
    # --- Preferred: Pillow JPEG (best compression, small payload) ---
    try:
        from PIL import Image  # type: ignore

        img = Image.frombytes("RGB", (width, height), rgb)
        b64, w, h = _encode_jpeg_under_budget(img)
        return b64, "jpeg", w, h
    except Exception:
        # Pillow missing or failed — use the Pillow-free PNG path below.
        pass

    # --- Fallback: PNG via mss.tools (NO Pillow required) ---
    try:
        from mss.tools import to_png  # type: ignore
    except Exception as exc:
        raise RuntimeError(
            "cannot encode screenshot: install Pillow or upgrade mss"
        ) from exc

    cur, w, h = rgb, width, height
    b64 = ""
    for _ in range(6):
        png = to_png(cur, (w, h), level=9)
        b64 = base64.b64encode(png).decode("ascii")
        if len(b64) <= MAX_SCREENSHOT_PNG_B64_BYTES:
            return b64, "png", w, h
        nw, nh = max(640, (w * 3) // 4), max(360, (h * 3) // 4)
        if nw >= w and nh >= h:
            break  # cannot shrink any further
        cur = _downscale_rgb(cur, w, h, nw, nh)
        w, h = nw, nh
    return b64, "png", w, h  # best effort (as small as we could make it)


def _task_screenshot(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    try:
        rgb, width, height = _grab_primary_rgb()
    except RuntimeError as exc:
        return "failed", {}, str(exc) or "no display"
    except Exception as exc:  # pragma: no cover - defensive
        return "failed", {}, "screenshot error: {}".format(type(exc).__name__)

    try:
        b64, fmt, w, h = _encode_screenshot(rgb, width, height)
    except RuntimeError as exc:
        return "failed", {}, str(exc)
    except Exception as exc:  # pragma: no cover - defensive
        return "failed", {}, "encode error: {}".format(type(exc).__name__)

    return (
        "done",
        {"screenshotBase64": b64, "format": fmt, "width": w, "height": h},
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
# 3-market tasks (all whitelist-guarded; back end re-validates). These delegate
# to the approved skills and record useful context to local memory.
# --------------------------------------------------------------------------- #

def _remember(kind: str, market: Optional[str], summary: str, data: Optional[dict] = None,
              user_request: Optional[str] = None) -> None:
    mem = _memory()
    if mem:
        try:
            mem.remember(kind, market, summary, data=data, user_request=user_request)
        except Exception:
            pass


def _task_monitor_market(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    market, err = _resolve_market(payload, state)
    if err:
        return "failed", {"market": payload.get("market")}, err
    res = skills.run_skill("market_api_reader", market=market, api=api)
    if not res.get("ok"):
        return "failed", {"market": market}, res.get("error", "market read failed")
    price = res.get("price")
    mem = _memory()
    if mem:
        try:
            mem.record_market(market, res.get("source", "twelve_data"), price, extra={"symbol": res.get("symbol")})
        except Exception:
            pass
    _remember("monitor_market", market, "{} price {}".format(market, price))
    return "done", {
        "market": market, "price": price, "symbol": res.get("symbol"),
        "source": res.get("source", "twelve_data"), "at": res.get("at"),
    }, None


def _task_check_market(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    market, err = _resolve_market(payload, state)
    if err:
        return "failed", {"market": payload.get("market")}, err
    res = skills.run_skill("market_api_reader", market=market, api=api)
    mem = _memory()
    recent = None
    if mem:
        try:
            if res.get("ok"):
                mem.record_market(market, res.get("source", "twelve_data"), res.get("price"),
                                  extra={"symbol": res.get("symbol")})
            recent = mem.summarize_market(market, minutes=120)
        except Exception:
            recent = None
    _remember("check_market", market, "checked {}".format(market), user_request=payload.get("user_request"))
    if not res.get("ok"):
        return "failed", {"market": market}, res.get("error", "market read failed")
    return "done", {
        "market": market, "price": res.get("price"), "source": res.get("source", "twelve_data"),
        "at": res.get("at"), "recent": recent,
    }, None


def _safe_chart_symbol(payload: Dict[str, Any], market: str) -> Optional[str]:
    """Return the payload's chart symbol ONLY if it maps back to the resolved
    market; otherwise None (so the opener falls back to a generic chart). This is
    defence in depth: never open a chart for a symbol outside the resolved market,
    and never follow an arbitrary payload.url."""
    sym = payload.get("symbol")
    if sym and markets.normalize_market(sym) == market:
        return sym
    return None


def _task_open_market(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    market, err = _resolve_market(payload, state)
    if err:
        return "failed", {"market": payload.get("market")}, err
    res = skills.run_skill("tradingview_opener", symbol=_safe_chart_symbol(payload, market), url=None)
    _remember("open_market", market, "opened {} chart".format(market), data={"url": res.get("url")})
    if not res.get("ok"):
        return "failed", {"market": market, "url": res.get("url")}, res.get("error", "could not open chart")
    return "done", {"market": market, "opened": True, "url": res.get("url")}, None


def _task_screenshot_market(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    market, err = _resolve_market(payload, state)
    if err:
        return "failed", {"market": payload.get("market")}, err
    res = skills.run_skill(
        "tradingview_screenshot", capture=_capture_screenshot,
        symbol=_safe_chart_symbol(payload, market), url=None, wait=payload.get("wait", 7),
    )
    _remember("screenshot_market", market, "captured {} chart".format(market), data={"url": res.get("url")})
    if not res.get("ok"):
        return "failed", {"market": market, "url": res.get("url")}, res.get("error", "screenshot failed")
    return "done", {
        "market": market, "screenshotBase64": res.get("screenshotBase64"), "format": res.get("format"),
        "width": res.get("width"), "height": res.get("height"), "url": res.get("url"),
    }, None


def _task_compare_market_sources(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    market, err = _resolve_market(payload, state)
    if err:
        return "failed", {"market": payload.get("market")}, err
    res = skills.run_skill("market_compare", market=market, api=api, memory=_memory())
    if not res.get("ok"):
        return "failed", {"market": market}, res.get("error", "compare failed")
    _remember("compare_market_sources", market, "compare {} diff {}".format(market, res.get("diff")))
    return "done", res, None


def _task_read_local_memory(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    mem = _memory()
    if not mem:
        return "failed", {}, "local memory unavailable"
    market = markets.normalize_market(payload.get("market")) if payload.get("market") else None
    res = skills.run_skill("local_memory_reader", memory=mem, market=market,
                           minutes=_int(payload.get("minutes"), 60), mode="entries")
    return ("done", res, None) if res.get("ok") else ("failed", {}, res.get("error", "memory read failed"))


def _task_summarize_recent_memory(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    mem = _memory()
    if not mem:
        return "failed", {}, "local memory unavailable"
    market = markets.normalize_market(payload.get("market")) if payload.get("market") else None
    res = skills.run_skill("local_memory_reader", memory=mem, market=market,
                           minutes=_int(payload.get("minutes"), 60), mode="summary")
    return ("done", res, None) if res.get("ok") else ("failed", {}, res.get("error", "summary failed"))


def _task_clear_old_memory(payload: Dict[str, Any], state: Dict[str, Any]) -> Result:
    mem = _memory()
    if not mem:
        return "failed", {}, "local memory unavailable"
    res = mem.clear_old(_int(payload.get("minutes"), 1440))
    total = res.get("entries_deleted", 0) + res.get("market_reads_deleted", 0)
    out = {"cleared": total}
    out.update(res)
    return "done", out, None


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #

_HANDLERS = {
    # generic / legacy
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
    # 3-market system
    "monitor_market": _task_monitor_market,
    "open_market": _task_open_market,
    "check_market": _task_check_market,
    "screenshot_market": _task_screenshot_market,
    "compare_market_sources": _task_compare_market_sources,
    "read_local_memory": _task_read_local_memory,
    "summarize_recent_memory": _task_summarize_recent_memory,
    "clear_old_memory": _task_clear_old_memory,
    # aliases the spec names explicitly
    "check_tradingview_status": _task_check_tradingview,
    "open_tradingview_chart": _task_open_market,  # market-validated (whitelist re-check)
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
