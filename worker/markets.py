"""
markets.py
==========

Worker-side market whitelist. Mirrors the backend's src/lib/markets.ts so the
worker can reject an unsupported market instantly, without a round-trip.

IMPORTANT: this is only a FAST LOCAL pre-check. The backend re-validates every
request (pairing, /api/worker/market, task creation) and remains the single
source of truth, so a stale worker can never smuggle an unsupported market
through. Hard focus: XAUUSD, BTCUSD, NAS100.
"""

from __future__ import annotations

from typing import List, Optional, Sequence

CANONICAL_MARKETS = ("XAUUSD", "BTCUSD", "NAS100")

MARKET_LABELS = {
    "XAUUSD": "Gold (XAU/USD)",
    "BTCUSD": "Bitcoin (BTC/USD)",
    "NAS100": "Nasdaq 100 (NAS100)",
}

# Every accepted spelling (already stripped to A-Z0-9, uppercased) -> canonical.
_ALIASES = {
    # Gold
    "XAUUSD": "XAUUSD", "XAU": "XAUUSD", "GOLD": "XAUUSD", "GC": "XAUUSD",
    "GC1": "XAUUSD", "GOLDUSD": "XAUUSD", "XAUUSDT": "XAUUSD", "GLD": "XAUUSD",
    # Bitcoin
    "BTCUSD": "BTCUSD", "BTC": "BTCUSD", "XBT": "BTCUSD", "XBTUSD": "BTCUSD",
    "BTCUSDT": "BTCUSD", "BTCUSDC": "BTCUSD", "BITCOIN": "BTCUSD",
    # Nasdaq 100
    "NAS100": "NAS100", "NAS": "NAS100", "NAS100USD": "NAS100", "US100": "NAS100",
    "USTEC": "NAS100", "USTECH": "NAS100", "USATEC": "NAS100", "USTEC100": "NAS100",
    "NDX": "NAS100", "NDX100": "NAS100", "NASDAQ": "NAS100", "NASDAQ100": "NAS100",
    "IXIC": "NAS100",
}


def normalize_market(value: Optional[str]) -> Optional[str]:
    """Reduce any symbol string to a canonical market, or None if unknown."""
    if not value:
        return None
    s = str(value).upper().strip()
    if ":" in s:
        s = s.rsplit(":", 1)[-1]  # drop exchange prefix, e.g. OANDA:XAUUSD
    s = "".join(ch for ch in s if ch.isalnum())  # drop "/", "!", ".", spaces
    if not s:
        return None
    if s in _ALIASES:
        return _ALIASES[s]
    if s in CANONICAL_MARKETS:
        return s
    return None


def is_allowed(value: Optional[str], allowed: Optional[Sequence[str]] = None) -> bool:
    """True if `value` resolves to an allowed market. `allowed` (from the backend
    heartbeat) overrides the built-in default when provided."""
    m = normalize_market(value)
    if not m:
        return False
    if allowed:
        return m in set(allowed)
    return m in CANONICAL_MARKETS


def default_markets() -> List[str]:
    return list(CANONICAL_MARKETS)
