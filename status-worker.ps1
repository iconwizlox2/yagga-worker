<#
.SYNOPSIS
    Show the Yagga worker status (task, process, pairing, background, website).
.DESCRIPTION
    Read-only. Never prints the worker token or any secret.
.NOTES
    powershell -ExecutionPolicy Bypass -File .\status-worker.ps1
#>
[CmdletBinding()]
param([string]$TaskName = "YaggaWorker")

$ScriptDir = $PSScriptRoot
$WorkerDir = Join-Path $ScriptDir "worker"
if (-not (Test-Path (Join-Path $WorkerDir "worker.py"))) {
    if (Test-Path (Join-Path $ScriptDir "worker.py")) { $WorkerDir = $ScriptDir }
}

Write-Host "Yagga worker status" -ForegroundColor Cyan
Write-Host "  Worker folder : $WorkerDir"

# Scheduled task
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Write-Host "  Scheduled task: present (State $($task.State))"
    $info = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($info) {
        Write-Host "     Last run   : $($info.LastRunTime)  (result $($info.LastTaskResult))"
        Write-Host "     Next run   : $($info.NextRunTime)"
    }
} else {
    Write-Host "  Scheduled task: not registered"
}

# Running process (scoped to THIS install's venv, not just the folder name)
$esc = [regex]::Escape((Join-Path $WorkerDir ".venv"))
$procs = @()
try {
    $procs = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match $esc -and $_.CommandLine -match 'worker\.py' }
} catch { }
$count = ($procs | Measure-Object).Count
Write-Host "  Running now   : $(if ($count -gt 0) { "yes ($count process)" } else { 'no' })"

# Pairing (presence only; NEVER print the token)
$token = Join-Path $WorkerDir "worker_token.json"
Write-Host "  Paired        : $(if (Test-Path $token) { 'yes' } else { 'no (run the installer)' })"

# Background install marker
$marker = Join-Path $WorkerDir ".background_installed"
Write-Host "  Background    : $(if (Test-Path $marker) { 'installed' } else { 'not installed' })"

# Local memory
$mem = Join-Path $WorkerDir "worker_memory.sqlite"
Write-Host "  Local memory  : $(if (Test-Path $mem) { 'present' } else { 'none yet' })"

# Website URL (from .env)
$envFile = Join-Path $WorkerDir ".env"
if (Test-Path $envFile) {
    $urlLine = Select-String -Path $envFile -Pattern '^\s*WEBSITE_URL\s*=' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($urlLine) { Write-Host "  Website       : $((($urlLine.Line -split '=', 2)[1]).Trim())" }
}
