<#
.SYNOPSIS
    Restart the Yagga worker (stop, then start).
.NOTES
    powershell -ExecutionPolicy Bypass -File .\restart-worker.ps1
#>
[CmdletBinding()]
param([string]$TaskName = "YaggaWorker")

& (Join-Path $PSScriptRoot "stop-worker.ps1") -TaskName $TaskName
Start-Sleep -Seconds 2
& (Join-Path $PSScriptRoot "start-worker.ps1") -TaskName $TaskName
Write-Host "Worker restarted." -ForegroundColor Green
