"""tradingview_screenshot — open a chart, let it render, then screenshot it.

The pixel capture is provided by the caller (a `capture` callable returning
(base64, format, width, height)) so this skill stays decoupled from the
screenshot backend and never needs Pillow.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

from . import tradingview_opener

NAME = "tradingview_screenshot"
PERMISSIONS = ["browser:open", "screen:capture"]
DESCRIPTION = "Open an allowed market's chart and capture a screenshot of it."


def run(
    capture: Callable[[], Any],
    symbol: Optional[str] = None,
    url: Optional[str] = None,
    wait: int = 7,
    **_,
) -> Dict[str, Any]:
    opened = tradingview_opener.run(symbol=symbol, url=url)
    if not opened.get("ok"):
        return {"ok": False, "url": opened.get("url"), "error": opened.get("error", "could not open chart")}

    try:
        w = int(wait)
    except (TypeError, ValueError):
        w = 7
    time.sleep(max(2, min(20, w)))  # let the chart render, never hang long

    try:
        b64, fmt, width, height = capture()
    except Exception as exc:
        return {"ok": False, "url": opened.get("url"), "error": str(exc) or "capture failed"}

    return {
        "ok": True,
        "screenshotBase64": b64,
        "format": fmt,
        "width": width,
        "height": height,
        "url": opened.get("url"),
    }
