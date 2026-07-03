"""
worker.py
=========

Main loop for the Yagga FX worker.

Flow:
  1. Ensure the worker is paired. If not, run interactive pairing (pair.py).
  2. Every HEARTBEAT_SECONDS:
       - POST /api/worker/heartbeat with status + meta (os, paused, uptime).
       - Apply commands.paused from the response.
       - Run each returned task via tasks.execute_task and POST its result.
       - If a task requested a restart, re-exec the process (os.execv) AFTER
         its result has been posted.
  3. Every cycle is wrapped in try/except so a single bad cycle never kills the
     worker. The loop survives network outages and 401s (token invalid/revoked
     -> log a warning and keep retrying; the token is NOT auto-deleted).

Security:
  * The worker token is NEVER printed or logged. Only masked/omitted.
  * Logs go to the console (UTC timestamps) and important errors are also
    forwarded to /api/worker/logs (best effort).
"""

from __future__ import annotations

import os
import platform
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

import api
import config
import tasks


# --------------------------------------------------------------------------- #
# Logging (console + optional backend forward). Never logs secrets.
# --------------------------------------------------------------------------- #

def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(level: str, message: str, *, forward: bool = False) -> None:
    """Log to console with a UTC timestamp; optionally forward to the backend.

    `forward=True` best-effort POSTs to /api/worker/logs. Forwarding failures
    are silent so logging can never break the loop.
    """
    line = "{} [{}] {}".format(_ts(), level.upper(), message)
    try:
        print(line, flush=True)
    except Exception:
        pass

    if forward and api.is_paired():
        try:
            api.send_log(level, message)
        except Exception:
            # Never let log forwarding raise.
            pass


# --------------------------------------------------------------------------- #
# Pairing guard
# --------------------------------------------------------------------------- #

def ensure_paired() -> bool:
    """Ensure a token exists; run interactive pairing if not.

    Returns True if paired (now or already), False if pairing failed.
    """
    if api.is_paired():
        return True

    log("warn", "Worker is not paired yet. Starting pairing...")
    try:
        import pair as pair_module

        return pair_module.run_pairing(force=False)
    except Exception as exc:
        log("error", "Pairing could not start: {}".format(type(exc).__name__))
        return False


# --------------------------------------------------------------------------- #
# Restart (re-exec)
# --------------------------------------------------------------------------- #

def _reexec() -> None:
    """Replace the current process with a fresh copy of the worker.

    Uses os.execv so the Scheduled Task / parent keeps the same PID slot.
    """
    log("info", "Restarting worker (re-exec)...", forward=True)
    try:
        python = sys.executable or "python"
        script = os.path.abspath(__file__)
        os.execv(python, [python, script])
    except Exception as exc:
        # If exec fails, fall back to a clean exit so a supervisor/Scheduled
        # Task can relaunch us.
        log("error", "Re-exec failed ({}); exiting for supervisor to restart".format(
            type(exc).__name__))
        raise SystemExit(3)


# --------------------------------------------------------------------------- #
# One heartbeat cycle
# --------------------------------------------------------------------------- #

def _open_memory():
    """Return the local memory instance, or None if it can't be opened."""
    try:
        import memory

        return memory.open_memory()
    except Exception:
        return None


def _run_one_task(task: Dict[str, Any], state: Dict[str, Any]) -> None:
    """Execute a single backend task and post its result. Never raises."""
    if not isinstance(task, dict):
        return
    task_id = task.get("id")
    task_type = task.get("type", "?")
    if not isinstance(task_id, str) or not task_id:
        log("warn", "Skipping task with no id (type={})".format(task_type))
        return

    log("info", "Executing task {} (type={})".format(task_id, task_type))
    status, result, error = tasks.execute_task(task, state)

    if status == "failed":
        log("warn", "Task {} failed: {}".format(task_id, error or "unknown"), forward=True)

    res = api.report_result(task_id, status, result=result, error=error)
    if not res.get("ok"):
        log("warn", "Could not post result for {}: {}".format(task_id, res.get("error", "unknown")))
    else:
        log("info", "Result posted for {} ({})".format(task_id, status))


def _monitor_watched(state: Dict[str, Any]) -> None:
    """Refresh each watched market into local memory on a cooldown. Records
    only — it NEVER sends Telegram (confirmed signals are the backend's job).
    """
    if state.get("paused"):
        return
    watched = state.get("watched_markets") or []
    if not watched:
        return
    now = time.time()
    due = state.setdefault("monitor_next", {})
    for m in watched:
        if now < due.get(m, 0):
            continue
        due[m] = now + config.MONITOR_SECONDS
        try:
            status, _result, error = tasks.execute_task(
                {"type": "monitor_market", "payload": {"market": m}}, state
            )
            if status == "failed":
                log("warn", "Monitor {} failed: {}".format(m, error or "unknown"))
            else:
                log("info", "Monitored {} (saved to local memory)".format(m))
        except Exception as exc:  # pragma: no cover - defensive
            log("warn", "Monitor {} crashed: {}".format(m, type(exc).__name__))
        # Only ONE market per cycle: a market read blocks for up to the HTTP read
        # timeout, so processing them one-at-a-time keeps the heartbeat responsive
        # (and naturally staggers the reads).
        return


def run_cycle(state: Dict[str, Any]) -> None:
    """Run a single heartbeat + task + monitor cycle. Never raises."""
    meta: Dict[str, Any] = {
        "os": platform.platform(),
        "paused": bool(state.get("paused", False)),
        "uptimeSec": int(max(0, time.time() - state["start_time"])),
        "backgroundInstalled": config.is_background_installed(),
        "watched": state.get("watched_markets") or [],
    }
    mem = _open_memory()
    if mem:
        try:
            st = mem.status()
            meta["memory"] = {
                "entries": st.get("entries"),
                "market_reads": st.get("market_reads"),
                "markets": st.get("markets"),
                "newest": st.get("newest"),
            }
        except Exception:
            pass

    resp = api.heartbeat(version=config.VERSION, status="online", meta=meta)

    if not resp.get("ok"):
        status = resp.get("status")
        if status == 401:
            # Token invalid or revoked. Do NOT crash, do NOT delete the token.
            log("warn",
                "Heartbeat rejected (401): token invalid or revoked. "
                "Will keep retrying. Re-pair from the website if this persists.")
        else:
            log("warn", "Heartbeat failed: {}".format(resp.get("error", "unknown")))
        return

    # Apply pause command from the backend, if present.
    commands = resp.get("commands")
    if isinstance(commands, dict) and "paused" in commands:
        new_paused = bool(commands["paused"])
        if new_paused != state.get("paused"):
            state["paused"] = new_paused
            log("info", "Paused state set to {} by backend command".format(new_paused))

    # Learn the live allow-list + which markets this device should watch.
    allowed = resp.get("allowedMarkets")
    if isinstance(allowed, list):
        state["allowed_markets"] = [str(x) for x in allowed if isinstance(x, str)]
    watched = resp.get("watchedMarkets")
    if isinstance(watched, list):
        state["watched_markets"] = [str(x) for x in watched if isinstance(x, str)]

    # Run any queued tasks (in order; a restart is deferred until the end).
    task_list = resp.get("tasks")
    if isinstance(task_list, list) and task_list:
        log("info", "Received {} task(s)".format(len(task_list)))
        for task in task_list:
            _run_one_task(task, state)

    # Background monitoring of watched markets (local memory only).
    _monitor_watched(state)

    # Handle a deferred restart request now that all results are posted.
    if state.get("restart_requested"):
        state["restart_requested"] = False
        _reexec()


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

def main() -> int:
    log("info", "Yagga worker starting. {}".format(config.summary()))

    if not config.WEBSITE_URL and not api.load_token_data().get("websiteUrl"):
        log("error",
            "WEBSITE_URL is not configured. Create worker/.env from "
            ".env.example and set WEBSITE_URL. Exiting.")
        return 2

    if not ensure_paired():
        log("error", "Worker is not paired and pairing failed. Exiting. "
                     "Run 'python pair.py' with a valid code from the website.")
        return 2

    state: Dict[str, Any] = {
        "paused": False,
        "start_time": time.time(),
        "version": config.VERSION,
        "restart_requested": False,
        # Markets: the backend sends the live lists on each heartbeat; these are
        # only the safe starting values before the first heartbeat.
        "allowed_markets": list(config.ALLOWED_MARKETS),
        "watched_markets": [],
        "monitor_next": {},
    }

    log("info", "Paired. Entering main loop (heartbeat every {}s).".format(
        config.HEARTBEAT_SECONDS))

    # The loop itself never dies: every cycle is guarded, and even unexpected
    # errors just sleep and retry.
    while True:
        cycle_started = time.time()
        try:
            run_cycle(state)
        except SystemExit:
            # Propagate intentional exits (e.g. failed re-exec fallback).
            raise
        except KeyboardInterrupt:
            log("info", "Interrupted by user. Shutting down.")
            return 0
        except Exception as exc:
            log("error", "Unexpected error in cycle: {}".format(type(exc).__name__),
                forward=True)

        # Sleep the remainder of the interval (accounting for cycle duration).
        elapsed = time.time() - cycle_started
        sleep_for = max(1.0, config.HEARTBEAT_SECONDS - elapsed)
        try:
            time.sleep(sleep_for)
        except KeyboardInterrupt:
            log("info", "Interrupted by user. Shutting down.")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
