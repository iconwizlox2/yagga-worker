"""
pair.py
=======

Interactive pairing for the Yagga FX worker.

Run once during install (the PowerShell installer calls this, but you can also
run it by hand):

    python pair.py
    # or
    python -m pair

It will:
  1. Check whether the worker is already paired (a token file exists). If so,
     it asks whether to re-pair.
  2. Read WEBSITE_URL from config/.env (or prompt for it, defaulting to
     https://www.yagga08.com).
  3. Prompt for the pairing code shown on the website's "Connect New Worker"
     page (unless a code is supplied via the YAGGA_PAIR_CODE env var, which the
     installer uses to pass the code non-interactively).
  4. POST /api/worker/pair and, on success, save {workerToken, deviceId,
     websiteUrl} to the token file with owner-only permissions.

Security: the worker token is NEVER printed. Only a masked confirmation and the
device id are shown.
"""

from __future__ import annotations

import os
import sys

import api
import config


def _prompt(text: str, default: str = "") -> str:
    """Prompt the user, returning the entered value or the default.

    In a NON-interactive context (no TTY — e.g. run by the installer or a
    Scheduled Task) we never block on input(); we return the default instead.
    This is what prevents the "stuck at the URL prompt" hang.
    """
    try:
        interactive = sys.stdin is not None and sys.stdin.isatty()
    except Exception:
        interactive = False
    if not interactive:
        return default
    suffix = " [{}]".format(default) if default else ""
    try:
        value = input("{}{}: ".format(text, suffix)).strip()
    except (EOFError, KeyboardInterrupt):
        value = ""
    return value or default


def _resolve_website_url() -> str:
    """Determine the website URL. Prefer .env/config; only prompt if unset."""
    if config.WEBSITE_URL:
        # Already configured via worker/.env — use it directly, no prompt.
        return config.WEBSITE_URL
    return _prompt("Website URL", "https://www.yagga08.com").rstrip("/")


def _resolve_code() -> str:
    """Get the pairing code from env (installer) or by prompting."""
    env_code = os.environ.get("YAGGA_PAIR_CODE", "").strip()
    if env_code:
        return env_code
    return _prompt("Pairing code (from the Connect New Worker page)").strip()


def _mask(token: str) -> str:
    """Return a masked representation of a token for safe display."""
    if not token:
        return "(empty)"
    if len(token) <= 8:
        return "*" * len(token)
    return token[:4] + "..." + token[-4:]


def run_pairing(force: bool = False) -> bool:
    """Perform pairing. Returns True on success, False otherwise."""
    print("=== Yagga Worker pairing ===")
    print("Device name : {}".format(config.DEVICE_NAME))
    print("Worker ver  : {}".format(config.VERSION))

    if api.is_paired() and not force:
        answer = _prompt(
            "This worker is already paired. Re-pair and overwrite the token? (y/N)",
            "N",
        )
        if answer.lower() not in ("y", "yes"):
            print("Keeping the existing pairing. Nothing changed.")
            return True

    website_url = _resolve_website_url()
    if not website_url:
        print("ERROR: A website URL is required to pair.")
        return False

    code = _resolve_code()
    if not code:
        print("ERROR: A pairing code is required. Get one from the website's "
              "'Connect New Worker' page.")
        return False

    print("Contacting {} ...".format(website_url))
    resp = api.pair(
        code=code,
        device_name=config.DEVICE_NAME,
        version=config.VERSION,
        website_url=website_url,
    )

    if not resp.get("ok"):
        # Never echo the code or any secret; just the backend error message.
        print("Pairing FAILED: {}".format(resp.get("error", "unknown error")))
        return False

    worker_token = resp.get("workerToken")
    device_id = resp.get("deviceId", "")
    if not isinstance(worker_token, str) or not worker_token:
        print("Pairing FAILED: backend did not return a worker token.")
        return False

    saved = api.save_token_data(worker_token, str(device_id), website_url)
    if not saved:
        print("Pairing succeeded but the token could NOT be saved to disk.")
        print("Check that the worker folder is writable, then try again.")
        return False

    print("Pairing SUCCESS.")
    print("  Device id : {}".format(device_id or "(none)"))
    print("  Token     : {} (stored securely, never shown in full)".format(
        _mask(worker_token)))
    print("  Saved to  : {}".format(config.TOKEN_FILE))
    return True


def main() -> int:
    force = "--force" in sys.argv or "-f" in sys.argv
    ok = run_pairing(force=force)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
