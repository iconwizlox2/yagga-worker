"""
Controlled local skill registry.

Skills are the ONLY capabilities the worker exposes to the task system. Each
skill lives in this package, declares its PERMISSIONS, and is invoked by name by
the task handlers. Rules (spec):
  * No skill is installed from the internet at runtime — all skills ship in the
    project and are reviewed.
  * No skill installs packages or runs arbitrary shell commands. (PowerShell can
    start/stop/restart the worker, but the worker/AI never executes shell.)
  * Each skill declares the permissions it uses, so the surface is auditable.
"""

from __future__ import annotations

from typing import Any, Dict, List

from . import (
    local_memory_reader,
    market_api_reader,
    market_compare,
    tradingview_opener,
    tradingview_screenshot,
    worker_health_check,
)

_MODULES = [
    market_api_reader,
    tradingview_opener,
    tradingview_screenshot,
    market_compare,
    local_memory_reader,
    worker_health_check,
]

REGISTRY = {m.NAME: m for m in _MODULES}


def get_skill(name: str):
    """Return the skill module registered under `name`, or None."""
    return REGISTRY.get(name)


def list_skills() -> List[Dict[str, Any]]:
    """Return an auditable list of every skill + its declared permissions."""
    return [
        {"name": m.NAME, "permissions": list(m.PERMISSIONS), "description": m.DESCRIPTION}
        for m in _MODULES
    ]


def run_skill(name: str, **kwargs) -> Dict[str, Any]:
    """Invoke a skill by name. Never raises; a failing skill returns an error
    dict so it can never crash the worker."""
    m = REGISTRY.get(name)
    if m is None:
        return {"ok": False, "error": "unknown skill: {}".format(name)}
    try:
        return m.run(**kwargs)
    except Exception as exc:  # pragma: no cover - defensive
        return {"ok": False, "error": "skill {} failed: {}".format(name, type(exc).__name__)}
