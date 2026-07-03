"""worker_health_check — CPU / memory / uptime snapshot (no secrets)."""

from __future__ import annotations

import platform
import time
from typing import Any, Dict

NAME = "worker_health_check"
PERMISSIONS = ["system:read"]
DESCRIPTION = "Report worker CPU%, memory% and uptime."


def run(start_time: float = 0.0, **_) -> Dict[str, Any]:
    cpu = None
    mem = None
    try:
        import psutil  # type: ignore

        cpu = psutil.cpu_percent(interval=0.3)
        mem = psutil.virtual_memory().percent
    except Exception:
        cpu = None
        mem = None
    uptime = int(max(0, time.time() - start_time)) if start_time else 0
    return {"ok": True, "cpu": cpu, "mem": mem, "uptimeSec": uptime, "os": platform.platform()}
