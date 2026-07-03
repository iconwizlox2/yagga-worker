"""
memory.py
=========

Local SQLite memory for the Yagga worker (worker_memory.sqlite, stored beside
the worker). It lets the worker answer questions like "watch BTCUSD and tell me
if it's ready" from history it already gathered, instead of starting cold.

Security rules (enforced here + by convention):
  * NEVER stores secrets (worker token, API keys, Telegram token). Callers pass
    only task context, market readings, summaries and preferences.
  * Long text is truncated before saving.
  * All queries are parameterized; the only interpolated identifiers are fixed
    internal table names ("prefs"/"system"), never user input.
  * Searchable by task type, market, timestamp and free text.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

_MAX_TEXT = 2000  # summaries / requests truncated to this many chars


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cutoff_iso(minutes: int) -> str:
    dt = datetime.now(timezone.utc) - timedelta(minutes=max(0, int(minutes)))
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _clip(text: Optional[str], limit: int = _MAX_TEXT) -> Optional[str]:
    if text is None:
        return None
    s = str(text)
    return s if len(s) <= limit else s[:limit]


class Memory:
    """Thread-safe SQLite-backed local memory. One instance per worker process."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        # check_same_thread=False + our own lock: safe across the loop + tasks.
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA journal_mode=WAL")
        except Exception:
            pass
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    task_type TEXT,
                    market TEXT,
                    summary TEXT,
                    data_json TEXT,
                    user_request TEXT
                );
                CREATE INDEX IF NOT EXISTS entries_market_ts ON entries(market, ts);
                CREATE INDEX IF NOT EXISTS entries_type_ts ON entries(task_type, ts);
                CREATE TABLE IF NOT EXISTS market_reads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    market TEXT NOT NULL,
                    source TEXT,
                    price REAL,
                    extra_json TEXT
                );
                CREATE INDEX IF NOT EXISTS market_reads_market_ts ON market_reads(market, ts);
                CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value TEXT, ts TEXT);
                CREATE TABLE IF NOT EXISTS system (key TEXT PRIMARY KEY, value TEXT, ts TEXT);
                """
            )
            self._db.commit()

    @staticmethod
    def _canon(market: Optional[str]) -> Optional[str]:
        if not market:
            return None
        try:
            from markets import normalize_market

            return normalize_market(market) or str(market)
        except Exception:
            return str(market)

    # --- writes -------------------------------------------------------------
    def remember(
        self,
        task_type: Optional[str],
        market: Optional[str],
        summary: Optional[str],
        data: Optional[dict] = None,
        user_request: Optional[str] = None,
    ) -> int:
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO entries (ts, task_type, market, summary, data_json, user_request) VALUES (?,?,?,?,?,?)",
                (
                    _utc_now_iso(),
                    _clip(task_type, 60),
                    self._canon(market),
                    _clip(summary),
                    _clip(json.dumps(data, default=str), 8000) if data is not None else None,
                    _clip(user_request),
                ),
            )
            self._db.commit()
            return int(cur.lastrowid or 0)

    def record_market(
        self, market: str, source: str, price: Optional[float], extra: Optional[dict] = None
    ) -> int:
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO market_reads (ts, market, source, price, extra_json) VALUES (?,?,?,?,?)",
                (
                    _utc_now_iso(),
                    self._canon(market) or str(market),
                    _clip(source, 40),
                    float(price) if isinstance(price, (int, float)) else None,
                    _clip(json.dumps(extra, default=str), 4000) if extra is not None else None,
                ),
            )
            self._db.commit()
            return int(cur.lastrowid or 0)

    # --- reads --------------------------------------------------------------
    def recent_entries(
        self, market: Optional[str] = None, task_type: Optional[str] = None, limit: int = 20
    ) -> List[Dict[str, Any]]:
        q = "SELECT * FROM entries WHERE 1=1"
        args: List[Any] = []
        if market:
            q += " AND market = ?"
            args.append(self._canon(market))
        if task_type:
            q += " AND task_type = ?"
            args.append(task_type)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        return [self._entry_row(r) for r in rows]

    def recent_market(self, market: str, minutes: int = 60, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM market_reads WHERE market = ? AND ts >= ? ORDER BY id DESC LIMIT ?",
                (self._canon(market), _cutoff_iso(minutes), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def summarize_market(self, market: str, minutes: int = 60) -> Dict[str, Any]:
        reads = self.recent_market(market, minutes=minutes, limit=1000)
        prices = [r["price"] for r in reads if isinstance(r["price"], (int, float))]
        out: Dict[str, Any] = {"market": self._canon(market), "count": len(reads), "windowMin": minutes}
        if prices:
            out.update(
                {
                    "min": min(prices),
                    "max": max(prices),
                    "mean": round(sum(prices) / len(prices), 6),
                    "first": prices[-1],
                    "last": prices[0],
                    "firstAt": reads[-1]["ts"],
                    "lastAt": reads[0]["ts"],
                }
            )
        return out

    def search(
        self, query: str, market: Optional[str] = None, task_type: Optional[str] = None, limit: int = 20
    ) -> List[Dict[str, Any]]:
        like = "%{}%".format(query)
        q = "SELECT * FROM entries WHERE (summary LIKE ? OR user_request LIKE ?)"
        args: List[Any] = [like, like]
        if market:
            q += " AND market = ?"
            args.append(self._canon(market))
        if task_type:
            q += " AND task_type = ?"
            args.append(task_type)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        return [self._entry_row(r) for r in rows]

    # --- prefs / system -----------------------------------------------------
    def set_pref(self, key: str, value: str) -> None:
        self._upsert("prefs", key, value)

    def get_pref(self, key: str) -> Optional[str]:
        return self._get("prefs", key)

    def set_system(self, key: str, value: str) -> None:
        self._upsert("system", key, value)

    def get_system(self, key: str) -> Optional[str]:
        return self._get("system", key)

    # --- maintenance --------------------------------------------------------
    def clear_old(self, minutes: int) -> Dict[str, int]:
        cutoff = _cutoff_iso(minutes)
        with self._lock:
            c1 = self._db.execute("DELETE FROM entries WHERE ts < ?", (cutoff,)).rowcount
            c2 = self._db.execute("DELETE FROM market_reads WHERE ts < ?", (cutoff,)).rowcount
            self._db.commit()
        return {"entries_deleted": int(c1 or 0), "market_reads_deleted": int(c2 or 0)}

    def status(self) -> Dict[str, Any]:
        with self._lock:
            entries = self._db.execute("SELECT COUNT(*) AS n FROM entries").fetchone()["n"]
            reads = self._db.execute("SELECT COUNT(*) AS n FROM market_reads").fetchone()["n"]
            oldest = self._db.execute("SELECT MIN(ts) AS t FROM market_reads").fetchone()["t"]
            newest = self._db.execute("SELECT MAX(ts) AS t FROM market_reads").fetchone()["t"]
            per = self._db.execute(
                "SELECT market, COUNT(*) AS n FROM market_reads GROUP BY market"
            ).fetchall()
        size = 0
        try:
            size = os.path.getsize(self.db_path)
        except Exception:
            pass
        return {
            "entries": int(entries or 0),
            "market_reads": int(reads or 0),
            "oldest": oldest,
            "newest": newest,
            "markets": {row["market"]: int(row["n"]) for row in per},
            "dbPath": self.db_path,
            "sizeBytes": size,
        }

    def close(self) -> None:
        try:
            with self._lock:
                self._db.close()
        except Exception:
            pass

    # --- helpers ------------------------------------------------------------
    def _upsert(self, table: str, key: str, value: str) -> None:
        # `table` is always a fixed literal from this module (never user input).
        with self._lock:
            self._db.execute(
                "INSERT INTO {} (key, value, ts) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, ts=excluded.ts".format(table),
                (str(key), _clip(str(value)), _utc_now_iso()),
            )
            self._db.commit()

    def _get(self, table: str, key: str) -> Optional[str]:
        with self._lock:
            row = self._db.execute(
                "SELECT value FROM {} WHERE key = ?".format(table), (str(key),)
            ).fetchone()
        return row["value"] if row else None

    @staticmethod
    def _entry_row(r: sqlite3.Row) -> Dict[str, Any]:
        d = dict(r)
        if d.get("data_json"):
            try:
                d["data"] = json.loads(d["data_json"])
            except Exception:
                d["data"] = None
        d.pop("data_json", None)
        return d


_SINGLETON: Optional[Memory] = None


def open_memory(db_path: Optional[str] = None) -> Memory:
    """Return a process-wide Memory instance. Defaults to config.MEMORY_FILE."""
    global _SINGLETON
    if _SINGLETON is not None:
        return _SINGLETON
    if db_path is None:
        try:
            import config

            db_path = config.MEMORY_FILE
        except Exception:
            db_path = "worker_memory.sqlite"
    _SINGLETON = Memory(db_path)
    return _SINGLETON
