# Yagga Worker (Windows)

The Yagga Worker is a small, safe program that runs on your Windows PC and
connects it to your Yagga website. It lets Yagga do simple desktop jobs for
you, such as taking a screenshot or opening a TradingView chart, and it reports
that your PC is online.

It is designed to be **safe and boring**: it does not trade, it does not click
around on its own, and it does not know any of your Telegram, market-data, or AI
passwords. It only holds one thing: a *worker token* that lets it talk to your
Yagga website.

---

## What it does

- Stays connected to your Yagga website (a small "heartbeat" every 30 seconds).
- Runs only the jobs your website sends it:
  - **Screenshot** of your main screen (only when asked).
  - **Open TradingView** in your default browser.
  - **Check** whether a TradingView window is open.
  - **Window status** (which windows are open / in front).
  - **Health** (how busy the CPU/memory are, how long it has been running).
  - **Restart / Pause / Resume / Status** controls.
- Runs 24/7 in the background, and can start automatically when you log in.

## What it does NOT do

- It does **not** connect to Telegram. Signals and Telegram are handled by the
  website, never by this program.
- It does **not** store your Telegram token, TwelveData key, or any AI key.
- It does **not** place trades, type into your apps, or click things on its own.
- It does **not** take screenshots unless the website specifically asks for one.

---

## Setup (the easy way)

You only need to do this once.

### 1. Install Python

1. Go to <https://www.python.org/downloads/> and download Python for Windows.
2. Run the installer and, on the very first screen, **tick the box that says
   "Add Python to PATH"** before clicking Install. This is important.

### 2. Run the installer

1. Download / copy the Yagga project folder to your PC.
2. Open the folder, find **`install-yaga-worker.ps1`**, right-click it, and
   choose **"Run with PowerShell"**.
   - If Windows warns about running scripts, you can instead open PowerShell and
     run:
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\install-yaga-worker.ps1
     ```
3. The installer will:
   - Check that Python is installed.
   - Set up everything the worker needs (in a private folder, no admin needed).
   - Ask you for your **Website URL** (just press Enter to accept
     `https://www.yagga08.com`).
   - Ask you for a **pairing code**.

### 3. Get your pairing code

1. Log in to your Yagga website.
2. Open the **"Connect New Worker"** page.
3. Copy the pairing code it shows you.
4. Paste it into the installer when it asks.

That's it. The worker will pair with your website and start running.

### 4. Keep it running 24/7 (optional but recommended)

During install you will be asked:

> Register a Windows Scheduled Task so the worker starts automatically at logon?

Choose **Yes** if you want the worker to start by itself every time you log in
to Windows, so it keeps your PC connected without you doing anything.

You can remove it later with:

```powershell
schtasks /Delete /TN "YaggaWorker" /F
```

---

## How it runs 24/7

If you accepted the Scheduled Task during install, Windows starts the worker
automatically whenever you log in. It runs quietly in the background and
reconnects on its own if your internet drops. You can leave your PC on and it
will keep Yagga connected.

To start it by hand at any time, open the `worker` folder and run:

```powershell
.\.venv\Scripts\python.exe worker.py
```

---

## Security notes

- The worker stores **only** a worker token, in `worker_token.json`. That file
  is kept private (owner-only) and is never committed to git.
- No Telegram token, no TwelveData key, and no AI key are ever stored or used by
  this worker.
- The worker uses a fixed, pinned list of Python packages. It never downloads or
  installs anything on its own while running.
- Secrets are never printed to the screen or written to logs.
- If your token is ever revoked from the website, the worker simply keeps
  retrying and logs a warning. Re-run pairing to connect it again.

---

## Troubleshooting

**"Python is not installed" during install**
Install Python from <https://www.python.org/downloads/> and be sure to tick
**"Add Python to PATH"**, then run the installer again.

**Pairing failed**
- Make sure the pairing code is fresh (get a new one from "Connect New Worker").
- Check the Website URL is correct (default is `https://www.yagga08.com`).
- Make sure the PC has internet access.

**Screenshots fail with "no display"**
This happens if the worker runs where there is no logged-in desktop session
(for example over a service with no screen). Run the worker while logged in to
Windows.

**The worker says "401 / token invalid"**
Your worker token was revoked or is no longer valid. Re-pair:

```powershell
.\.venv\Scripts\python.exe pair.py
```

**Re-pair from scratch**
Delete `worker_token.json` in the `worker` folder, then run `pair.py` again
with a new code.

**Stop the auto-start**
```powershell
schtasks /Delete /TN "YaggaWorker" /F
```
