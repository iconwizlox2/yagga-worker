"""market_compare — compare the backend (Twelve Data) price with the most recent
locally-remembered price for a market, and produce a mismatch score.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

NAME = "market_compare"
PERMISSIONS = ["network:backend", "memory:read"]
DESCRIPTION = "Compare backend price vs the last locally-remembered price for a market."


def run(market: str, api, memory=None, **_) -> Dict[str, Any]:
    resp = api.get_market(market)
    if not resp.get("ok"):
        return {"ok": False, "market": market, "error": resp.get("error", "market fetch failed")}

    backend_price = resp.get("price")
    canonical = resp.get("market", market)

    local_price: Optional[float] = None
    try:
        if memory is not None:
            reads = memory.recent_market(canonical, minutes=1440, limit=1)
            if reads:
                local_price = reads[0].get("price")
    except Exception:
        local_price = None

    diff = None
    mismatch = None
    if isinstance(backend_price, (int, float)) and isinstance(local_price, (int, float)) and local_price:
        diff = round(backend_price - local_price, 6)
        mismatch = round(abs(backend_price - local_price) / abs(local_price), 6)

    return {
        "ok": True,
        "market": canonical,
        "backend_price": backend_price,
        "local_price": local_price,
        "diff": diff,
        "mismatchScore": mismatch,
        "source": resp.get("source", "twelve_data"),
    }
