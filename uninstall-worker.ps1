<#
.SYNOPSIS
    Uninstall the Yagga background worker.
.DESCRIPTION
    Stops the worker, removes the Scheduled Task and the background marker. With
    -Purge it also deletes the virtual environment, the worker token (unpair) and
    the local memory database. The worker folder itself is never deleted.
.NOTES
    powershell -ExecutionPolicy Bypass -File .\uninstall-worker.ps1
    powershell -ExecutionPolicy Bypass -File .\uninstall-worker.ps1 -Purge
#>
[CmdletBinding()]
param(
    [string]$TaskName = "YaggaWorker",
    [switch]$Purge
)

$ScriptDir = $PSScriptRoot
$WorkerDir = Join-Path $ScriptDir "worker"
if (-not (Test-Path (Join-Path $WorkerDir "worker.py"))) {
    if (Test-Path (Join-Path $ScriptDir "worker.py")) { $WorkerDir = $ScriptDir }
}

# Stop any running worker process for THIS install (scoped to its venv path so
# we never kill an unrelated python process or a sibling install).
$esc = [regex]::Escape((Join-Path $WorkerDir ".venv"))
try {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match $esc -and $_.CommandLine -match 'worker\.py' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
} catch { }

# Remove the scheduled task (modern cmdlet, then schtasks fallback).
try {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
} catch { }
schtasks /Delete /TN $TaskName /F 2>$null | Out-Null
Write-Host "Removed scheduled task '$TaskName' (if it existed)." -ForegroundColor Green

# Remove the background marker.
Remove-Item (Join-Path $WorkerDir ".background_installed") -Force -ErrorAction SilentlyContinue
Write-Host "Removed the background marker." -ForegroundColor Green

if ($Purge) {
    Remove-Item (Join-Path $WorkerDir ".venv") -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $WorkerDir "worker_token.json") -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $WorkerDir "worker_memory.sqlite*") -Force -ErrorAction SilentlyContinue
    Write-Host "Purged the virtual environment, worker token and local memory." -ForegroundColor Green
} else {
    Write-Host "Kept the virtual environment and pairing. Use -Purge to remove them." -ForegroundColor Yellow
}

Write-Host "Uninstall complete. The worker folder itself was not deleted." -ForegroundColor Cyan
