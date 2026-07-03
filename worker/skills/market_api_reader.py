"""market_api_reader — read a market's live price via the website backend.

Twelve Data stays server-side; the worker never holds any API key. Whitelisting
is enforced by the backend (it returns rejected=True for unsupported markets).
"""

from __future__ import annotations

from typing import Any, Dict

NAME = "market_api_reader"
PERMISSIONS = ["network:backend"]
DESCRIPTION = "Fetch a market's live price from the website backend (server-side Twelve Data)."


def run(market: str, api, **_) -> Dict[str, Any]:
    resp = api.get_market(market)
    if not resp.get("ok"):
        return {
            "ok": False,
            "market": market,
            "error": resp.get("error", "market fetch failed"),
            "rejected": bool(resp.get("rejected")),
        }
    return {
        "ok": True,
        "market": resp.get("market", market),
        "price": resp.get("price"),
        "symbol": resp.get("symbol"),
        "at": resp.get("at"),
        "source": resp.get("source", "twelve_data"),
    }
