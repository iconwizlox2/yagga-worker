<#
.SYNOPSIS
    Start the Yagga worker.
.DESCRIPTION
    Starts the background Scheduled Task if it is registered; otherwise launches
    the worker hidden from the local worker/ folder. Safe to run any time.
.NOTES
    powershell -ExecutionPolicy Bypass -File .\start-worker.ps1
#>
[CmdletBinding()]
param([string]$TaskName = "YaggaWorker")

$ScriptDir = $PSScriptRoot
$WorkerDir = Join-Path $ScriptDir "worker"
if (-not (Test-Path (Join-Path $WorkerDir "worker.py"))) {
    if (Test-Path (Join-Path $ScriptDir "worker.py")) { $WorkerDir = $ScriptDir }
}

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Start-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Write-Host "Started background task '$TaskName'." -ForegroundColor Green
    exit 0
}

$pythonw = Join-Path $WorkerDir ".venv\Scripts\pythonw.exe"
$python  = Join-Path $WorkerDir ".venv\Scripts\python.exe"
$exe = if (Test-Path $pythonw) { $pythonw } elseif (Test-Path $python) { $python } else { $null }
if (-not $exe) {
    Write-Host "Worker environment not found. Run install-yaga-worker.ps1 first." -ForegroundColor Yellow
    exit 1
}
Start-Process -FilePath $exe -ArgumentList "worker.py" -WorkingDirectory $WorkerDir -WindowStyle Hidden
Write-Host "Started the worker in the background." -ForegroundColor Green
