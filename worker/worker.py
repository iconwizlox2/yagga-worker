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

def run_cycle(state: Dict[str, Any]) -> None:
    """Run a single heartbeat + task cycle. Never raises."""
    meta = {
        "os": platform.platform(),
        "paused": bool(state.get("paused", False)),
        "uptimeSec": int(max(0, time.time() - state["start_time"])),
    }

    resp = api.heartbeat(
        version=config.VERSION,
        status="online",
        meta=meta,
    )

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

    task_list = resp.get("tasks")
    if not isinstance(task_list, list) or not task_list:
        return

    log("info", "Received {} task(s)".format(len(task_list)))

    # Execute tasks in order. A restart is deferred until after its result is
    # posted (and until after the current batch, so we don't drop queued work).
    for task in task_list:
        if not isinstance(task, dict):
            continue
        task_id = task.get("id")
        task_type = task.get("type", "?")
        if not isinstance(task_id, str) or not task_id:
            log("warn", "Skipping task with no id (type={})".format(task_type))
            continue

        log("info", "Executing task {} (type={})".format(task_id, task_type))
        status, result, error = tasks.execute_task(task, state)

        if status == "failed":
            log("warn", "Task {} failed: {}".format(task_id, error or "unknown"),
                forward=True)

        res = api.report_result(task_id, status, result=result, error=error)
        if not res.get("ok"):
            log("warn", "Could not post result for {}: {}".format(
                task_id, res.get("error", "unknown")))
        else:
            log("info", "Result posted for {} ({})".format(task_id, status))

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
