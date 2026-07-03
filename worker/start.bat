@echo off
REM ============================================================
REM  Yagga FX worker — double-click this file to start it.
REM  (Or it auto-starts at logon if you enabled that at install.)
REM ============================================================
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo.
  echo   The worker is not set up yet on this PC.
  echo   Run  install-yaga-worker.ps1  first, then use this file.
  echo.
  pause
  exit /b 1
)

echo Starting the Yagga FX worker...  (close this window to stop it)
echo.
".venv\Scripts\python.exe" worker.py

echo.
echo Worker stopped.
pause
