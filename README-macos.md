# Yagga FX worker on macOS

The worker's Python is cross-platform, so nothing in `worker/` changes between
Windows and macOS. Only the launcher differs: Windows uses a Scheduled Task,
macOS uses a launchd LaunchAgent.

## Install

1. In Telegram, as an admin, get a pairing code. It expires in 10 minutes:

       /connect_worker

2. On the Mac:

       git clone https://github.com/iconwizlox2/yagga-worker.git
       cd yagga-worker
       bash install-yagga-worker-macos.sh

   Accept the default website URL, paste the pairing code, and say yes to
   starting at login.

3. **Grant Screen Recording.** macOS blocks screen capture until you allow it,
   so chart screenshots come back blank without this:

       System Settings → Privacy & Security → Screen Recording
       → enable the Python from worker/.venv/bin

   Then: `bash restart-worker.sh`

4. Confirm from Telegram:

       /worker_status
       /screenshot_xauusd

## Day to day

| Command | What it does |
| --- | --- |
| `bash status-worker.sh` | Running? paired? plus the last log lines |
| `bash restart-worker.sh` | Restart (use after granting permissions) |
| `bash stop-worker.sh` | Stop, keeping the agent installed |
| `bash start-worker.sh` | Start again |
| `bash uninstall-worker.sh` | Remove the background agent, keep the token |
| `bash uninstall-worker.sh --purge` | Also remove token, config, venv and memory |

Logs: `worker/logs/worker.log` and `worker/logs/worker.err.log`.

## Notes

- **`pygetwindow` has no macOS build.** The worker imports it lazily and reports
  "not available on this platform", so only window-title verification is lost.
  Everything else, including screenshots, works.
- **Pillow is optional.** Without it screenshots are PNG via `mss.tools`; with
  it they are smaller JPEGs. A missing Pillow wheel never blocks the install.
- **The worker holds no API keys.** It carries only the pairing-issued token and
  asks the website for prices, so Telegram, Twelve Data and AI keys stay
  server-side.
- **Only one worker should run at a time.** Commands are routed to whichever
  device checked in most recently, so stop the old machine's worker before
  pairing a new one.
