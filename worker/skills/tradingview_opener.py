"""tradingview_opener — open a TradingView chart in the default browser.

Only opens a chart URL; it never types, clicks, logs in, or trades.
"""

from __future__ import annotations

import webbrowser
from typing import Any, Dict, Optional

NAME = "tradingview_opener"
PERMISSIONS = ["browser:open"]
DESCRIPTION = "Open the TradingView chart for an allowed market in the browser."


def _build_url(symbol: Optional[str], url: Optional[str]) -> str:
    if url:
        return url
    if symbol:
        safe = "".join(ch for ch in symbol if ch.isalnum() or ch in (":", "_", "-"))
        return "https://www.tradingview.com/chart/?symbol=" + safe
    return "https://www.tradingview.com/chart/"


def run(symbol: Optional[str] = None, url: Optional[str] = None, **_) -> Dict[str, Any]:
    target = _build_url(symbol, url)
    try:
        opened = webbrowser.open(target, new=2)
    except Exception as exc:
        return {"ok": False, "url": target, "error": "could not open browser: {}".format(type(exc).__name__)}
    if not opened:
        return {"ok": False, "url": target, "opened": False, "error": "no browser available"}
    return {"ok": True, "opened": True, "url": target}
