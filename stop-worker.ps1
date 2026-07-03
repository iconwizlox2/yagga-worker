<#
.SYNOPSIS
    Stop the Yagga worker.
.DESCRIPTION
    Stops the background Scheduled Task (so it will not relaunch) and terminates
    any running worker process for THIS worker folder. Idempotent.
.NOTES
    powershell -ExecutionPolicy Bypass -File .\stop-worker.ps1
#>
[CmdletBinding()]
param([string]$TaskName = "YaggaWorker")

$ScriptDir = $PSScriptRoot
$WorkerDir = Join-Path $ScriptDir "worker"
if (-not (Test-Path (Join-Path $WorkerDir "worker.py"))) {
    if (Test-Path (Join-Path $ScriptDir "worker.py")) { $WorkerDir = $ScriptDir }
}

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

# Scope to THIS install's venv path (not just the folder) so we never kill an
# unrelated python process or a sibling install that shares a path prefix.
$esc = [regex]::Escape((Join-Path $WorkerDir ".venv"))
$stopped = 0
try {
    $procs = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match $esc -and $_.CommandLine -match 'worker\.py' }
    foreach ($p in $procs) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
        $stopped++
    }
} catch { }

Write-Host "Stopped $stopped worker process(es) and the scheduled task." -ForegroundColor Green
