"""local_memory_reader — read or summarize the worker's local SQLite memory."""

from __future__ import annotations

from typing import Any, Dict, Optional

NAME = "local_memory_reader"
PERMISSIONS = ["memory:read"]
DESCRIPTION = "Read or summarize the worker's local SQLite memory."


def run(memory, market: Optional[str] = None, minutes: int = 60, mode: str = "summary", **_) -> Dict[str, Any]:
    if memory is None:
        return {"ok": False, "error": "local memory unavailable"}

    if mode == "entries":
        entries = memory.recent_entries(market=market, limit=10)
        text = "\n".join(
            "• {} {}: {}".format(e.get("market") or "-", e.get("task_type") or "", (e.get("summary") or "")[:80])
            for e in entries
        ) or "No memory yet."
        return {"ok": True, "mode": "entries", "market": market, "entries": entries, "summary": text}

    if market:
        s = memory.summarize_market(market, minutes=minutes)
        if s.get("count"):
            text = "{}: {} readings in {}m · last {} (min {} / max {})".format(
                s.get("market"), s.get("count"), minutes, s.get("last"), s.get("min"), s.get("max")
            )
        else:
            text = "No recent readings for {} in the last {}m.".format(market, minutes)
        return {"ok": True, "mode": "summary", "market": s.get("market"), "summary": text, "stats": s}

    st = memory.status()
    text = "Memory: {} notes · {} market readings across {} market(s).".format(
        st.get("entries"), st.get("market_reads"), len(st.get("markets", {}))
    )
    return {"ok": True, "mode": "status", "summary": text, "status": st}
