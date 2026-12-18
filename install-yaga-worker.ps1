<#
.SYNOPSIS
    Installer for the Yagga FX worker (Windows).

.DESCRIPTION
    Safe and idempotent. This script:
      * Checks that Python is installed (python or py). If missing, prints the
        python.org link and exits.
      * Uses the local worker/ folder if present; otherwise clones the Yagga
        repo into a target folder and uses the worker/ inside it.
      * Creates a virtual environment in worker/.venv and installs the PINNED
        dependencies from requirements.txt (nothing else).
      * Prompts for WEBSITE_URL (default https://www.yagga08.com) and a pairing
        code, writes worker/.env, and runs pairing (python pair.py).
      * Offers to register a Windows Scheduled Task so the worker starts at
        logon (asks first).
      * Starts the worker and prints next steps.

    The worker token is NEVER echoed by this script.

.NOTES
    Run with:
        powershell -ExecutionPolicy Bypass -File .\install-yaga-worker.ps1
#>

[CmdletBinding()]
param(
    # Where to clone the repo if the local worker/ folder is not present.
    [string]$TargetDir = (Join-Path $env:USERPROFILE "yagga"),
    # Git repository used only when a local worker/ folder is not found.
    # Must be the PUBLIC worker repo: the website repo is private, so cloning it
    # on the trader's machine fails or prompts for credentials they do not have.
    [string]$RepoUrl = "https://github.com/iconwizlox2/yagga-worker.git",
    # Name of the Scheduled Task.
    [string]$TaskName = "YaggaWorker"
)

$ErrorActionPreference = "Stop"

function Write-Section($text) {
    Write-Host ""
    Write-Host "==== $text ====" -ForegroundColor Cyan
}

function Write-Ok($text)   { Write-Host "  [OK]  $text" -ForegroundColor Green }
function Write-Info($text) { Write-Host "  $text" }
function Write-Warn2($text) { Write-Host "  [!]   $text" -ForegroundColor Yellow }
function Write-Err2($text)  { Write-Host "  [X]   $text" -ForegroundColor Red }

# --------------------------------------------------------------------------- #
# 1. Locate a Python launcher
# --------------------------------------------------------------------------- #
function Get-PythonCommand {
    # Prefer the 'py' launcher (Windows), then 'python'. Verify it actually runs.
    foreach ($candidate in @("py", "python")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($null -ne $cmd) {
            try {
                $ver = & $candidate --version 2>&1
                if ($LASTEXITCODE -eq 0 -and $ver -match "Python") {
                    return $candidate
                }
            } catch {
                # try next candidate
            }
        }
    }
    return $null
}

Write-Section "Checking Python"
$python = Get-PythonCommand
if ($null -eq $python) {
    Write-Err2 "Python was not found on this PC."
    Write-Info "Please install Python from:"
    Write-Info "    https://www.python.org/downloads/"
    Write-Info "IMPORTANT: on the first installer screen, tick"
    Write-Info "'Add Python to PATH' before clicking Install."
    Write-Info "Then run this installer again."
    exit 1
}
$pyVersion = (& $python --version 2>&1)
Write-Ok "Found $python ($pyVersion)"

# --------------------------------------------------------------------------- #
# 2. Locate the worker/ folder (local preferred, else clone)
# --------------------------------------------------------------------------- #
Write-Section "Locating the worker files"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$localWorker = Join-Path $scriptDir "worker"

$workerDir = $null
if (Test-Path (Join-Path $localWorker "worker.py")) {
    $workerDir = $localWorker
    Write-Ok "Using local worker folder: $workerDir"
} else {
    Write-Info "No local worker/ folder found. The repo needs to be cloned."
    $git = Get-Command git -ErrorAction SilentlyContinue
    if ($null -eq $git) {
        Write-Err2 "git is not installed and no local worker/ folder was found."
        Write-Info "Either run this script from inside the cloned Yagga repo, or"
        Write-Info "install git from https://git-scm.com/download/win and retry."
        exit 1
    }

    $targetWorker = Join-Path $TargetDir "worker"
    if (Test-Path (Join-Path $targetWorker "worker.py")) {
        Write-Ok "Repo already present at $TargetDir"
    } else {
        Write-Info "Cloning $RepoUrl into $TargetDir ..."
        if (-not (Test-Path $TargetDir)) {
            git clone $RepoUrl $TargetDir
        } else {
            # Directory exists but no worker.py: clone into a fresh subfolder.
            $TargetDir = Join-Path $TargetDir ("yagga-" + (Get-Date -Format "yyyyMMddHHmmss"))
            git clone $RepoUrl $TargetDir
        }
        $targetWorker = Join-Path $TargetDir "worker"
    }

    if (-not (Test-Path (Join-Path $targetWorker "worker.py"))) {
        Write-Err2 "Could not find worker/worker.py after cloning."
        exit 1
    }
    $workerDir = $targetWorker
    Write-Ok "Using worker folder: $workerDir"
}

Set-Location $workerDir

# --------------------------------------------------------------------------- #
# 3. Create venv + install pinned dependencies
# --------------------------------------------------------------------------- #
Write-Section "Setting up the Python environment"

$venvDir = Join-Path $workerDir ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$venvPythonw = Join-Path $venvDir "Scripts\pythonw.exe"  # windowless python (background)

if (Test-Path $venvPython) {
    Write-Ok "Virtual environment already exists (.venv)"
} else {
    Write-Info "Creating virtual environment in .venv ..."
    & $python -m venv $venvDir
    if (-not (Test-Path $venvPython)) {
        Write-Err2 "Failed to create the virtual environment."
        exit 1
    }
    Write-Ok "Virtual environment created"
}

$reqFile = Join-Path $workerDir "requirements.txt"
if (-not (Test-Path $reqFile)) {
    Write-Err2 "requirements.txt not found in the worker folder."
    exit 1
}

Write-Info "Upgrading pip ..."
& $venvPython -m pip install --upgrade pip | Out-Null

Write-Info "Installing pinned dependencies (this can take a minute) ..."
& $venvPython -m pip install -r $reqFile
if ($LASTEXITCODE -ne 0) {
    Write-Err2 "Dependency installation failed. Check your internet connection."
    exit 1
}
Write-Ok "Dependencies installed"

# --------------------------------------------------------------------------- #
# 4. Configure .env
# --------------------------------------------------------------------------- #
Write-Section "Configuration"

$defaultUrl = "https://www.yagga08.com"
$websiteUrl = Read-Host "Website URL (press Enter for $defaultUrl)"
if ([string]::IsNullOrWhiteSpace($websiteUrl)) {
    $websiteUrl = $defaultUrl
}
$websiteUrl = $websiteUrl.TrimEnd("/")

$envPath = Join-Path $workerDir ".env"
$envContent = @(
    "WEBSITE_URL=$websiteUrl",
    "DEVICE_NAME=",
    "HEARTBEAT_SECONDS=30"
) -join "`r`n"
Set-Content -Path $envPath -Value $envContent -Encoding ASCII
Write-Ok "Wrote configuration to .env (WEBSITE_URL=$websiteUrl)"

# --------------------------------------------------------------------------- #
# 5. Pairing
# --------------------------------------------------------------------------- #
Write-Section "Pairing with your Yagga website"
Write-Info "Open your Yagga website's 'Connect New Worker' page and copy the"
Write-Info "pairing code shown there."
$pairCode = Read-Host "Paste the pairing code"

if ([string]::IsNullOrWhiteSpace($pairCode)) {
    Write-Warn2 "No pairing code entered. Skipping pairing for now."
    Write-Info  "You can pair later by running:"
    Write-Info  "    `"$venvPython`" pair.py"
} else {
    # Pass the code + URL to pair.py via environment variables so it never has
    # to appear on a command line (and the token is never echoed back).
    $env:YAGGA_PAIR_CODE = $pairCode
    $env:WEBSITE_URL = $websiteUrl
    try {
        & $venvPython pair.py --force
        $pairExit = $LASTEXITCODE
    } finally {
        # Clear the sensitive env var from this session.
        Remove-Item Env:\YAGGA_PAIR_CODE -ErrorAction SilentlyContinue
    }

    if ($pairExit -ne 0) {
        Write-Err2 "Pairing did not complete. You can retry with:"
        Write-Info "    `"$venvPython`" pair.py"
    } else {
        Write-Ok "Paired successfully"
    }
}

# --------------------------------------------------------------------------- #
# 6. Background install (Scheduled Task: start at logon, hidden, auto-restart)
# --------------------------------------------------------------------------- #
Write-Section "Run in the background (recommended)"
Write-Info "This registers a Windows Scheduled Task so the worker starts"
Write-Info "automatically at logon, runs hidden (no window), and restarts itself"
Write-Info "if it ever stops. Install once and you never open anything again."
$answer = Read-Host "Install the background worker now? (Y/n)"
if ($answer -match '^(n|no)$') {
    Write-Info "Skipped. The worker will only run when you start it manually."
} else {
    $workerScript = Join-Path $workerDir "worker.py"
    # Prefer pythonw.exe so there is no console window in the background.
    $runExe = if (Test-Path $venvPythonw) { $venvPythonw } else { $venvPython }
    $markerPath = Join-Path $workerDir ".background_installed"
    $registered = $false
    try {
        $action    = New-ScheduledTaskAction -Execute $runExe -Argument "worker.py" -WorkingDirectory $workerDir
        $trigger   = New-ScheduledTaskTrigger -AtLogOn
        $settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                        -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
                        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
        $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
            -Settings $settings -Principal $principal -Force -ErrorAction Stop | Out-Null
        $registered = $true
        Write-Ok "Background task '$TaskName' registered (starts at logon, auto-restarts)."
    } catch {
        Write-Warn2 "Modern task registration failed: $($_.Exception.Message)"
        Write-Info  "Falling back to a basic logon task ..."
        try {
            # Backslash-escape the inner quotes so schtasks receives them intact
            # even when the path contains spaces (e.g. C:\Users\John Smith\...).
            $taskCmd = '\"' + $runExe + '\" \"' + $workerScript + '\"'
            schtasks /Create /SC ONLOGON /TN $TaskName /TR $taskCmd /RL LIMITED /F | Out-Null
            if ($LASTEXITCODE -eq 0) {
                $registered = $true
                Write-Ok "Background task '$TaskName' created (basic logon task)."
            } else {
                Write-Warn2 "Could not create the Scheduled Task (exit $LASTEXITCODE)."
            }
        } catch {
            Write-Warn2 "Could not create the Scheduled Task: $($_.Exception.Message)"
        }
    }
    if ($registered) {
        # Marker file: the worker reads this and reports backgroundInstalled=true
        # to the website dashboard.
        try {
            Set-Content -Path $markerPath -Value ((Get-Date).ToString("s") + " " + $TaskName) -Encoding ASCII
        } catch { }
        Write-Info "Manage it later with: .\status-worker.ps1 / .\restart-worker.ps1 / .\uninstall-worker.ps1"
    }
}

# --------------------------------------------------------------------------- #
# 7. Start the worker
# --------------------------------------------------------------------------- #
Write-Section "Starting the worker"
Write-Info "The worker is starting now. Leave this window open, or close it and"
Write-Info "rely on the Scheduled Task (if you created one)."
Write-Info ""
Write-Info "To start it again later, run from the worker folder:"
Write-Info "    `"$venvPython`" worker.py"
Write-Host ""
Write-Ok "Setup complete."
Write-Host ""

# Launch now so it's running immediately (hidden if pythonw is available).
$workerScript = Join-Path $workerDir "worker.py"
try {
    if (Test-Path $venvPythonw) {
        Start-Process -FilePath $venvPythonw -ArgumentList "worker.py" -WorkingDirectory $workerDir -WindowStyle Hidden
        Write-Ok "Worker launched in the background (hidden)."
    } else {
        Start-Process -FilePath $venvPython -ArgumentList "`"$workerScript`"" -WorkingDirectory $workerDir
        Write-Ok "Worker launched in a new window."
    }
} catch {
    Write-Warn2 "Could not auto-launch the worker. Start it manually:"
    Write-Info  "    `"$venvPython`" worker.py"
}
