<#
.SYNOPSIS
Restart Task Manager local services.

.DESCRIPTION
Stops existing project runtime processes, then starts detached local services:
- Temporal dev server on 127.0.0.1:7233
- Temporal worker on task queue configured by the app
- FastAPI/Uvicorn API on 127.0.0.1:8000

The services are started with Start-Process so they are not tied to a Claude Code
background task timeout. Logs are written under .claude/run-logs/service-restart.
#>

param(
    [string]$HostAddress = "127.0.0.1",
    [int]$ApiPort = 8000,
    [switch]$SkipVerify
)

$ErrorActionPreference = "Stop"

$ProjectRoot = $PSScriptRoot
$SqlitePath = Join-Path $ProjectRoot "task_manager.db"
$TemporalHome = Join-Path $ProjectRoot ".temporal"
$LogDir = Join-Path $ProjectRoot ".claude\run-logs\service-restart"
$DiagnosticsLogDir = Join-Path $LogDir "api-diagnostics"

New-Item -ItemType Directory -Force -Path $LogDir, $DiagnosticsLogDir | Out-Null

function Stop-ProjectRuntime {
    $currentPid = $PID
    $matches = Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $currentPid -and (
            $_.Name -eq "temporal.exe" -or
            (
                ($_.Name -eq "python.exe" -or $_.Name -eq "pwsh.exe" -or $_.Name -eq "powershell.exe") -and
                (
                    $_.CommandLine -like "*python -m app.temporal_app.worker*" -or
                    $_.CommandLine -like "*python -m uvicorn app.main:app*" -or
                    $_.CommandLine -like "*uvicorn app.main:app*" -or
                    $_.CommandLine -like "*temporal server start-dev*"
                )
            )
        )
    }

    $count = @($matches).Count
    foreach ($process in $matches) {
        try {
            Stop-Process -Id $process.ProcessId -Force -Confirm:$false
        } catch {
            Write-Warning "Failed to stop PID $($process.ProcessId): $($_.Exception.Message)"
        }
    }

    Write-Host "Stopped $count runtime process(es)."
}

function Start-DetachedService {
    param(
        [Parameter(Mandatory)] [string]$Name,
        [Parameter(Mandatory)] [string]$Command,
        [Parameter(Mandatory)] [string]$OutFile,
        [Parameter(Mandatory)] [string]$ErrFile
    )

    $shell = (Get-Process -Id $PID).Path
    $process = Start-Process `
        -FilePath $shell `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $Command) `
        -WorkingDirectory $ProjectRoot `
        -RedirectStandardOutput $OutFile `
        -RedirectStandardError $ErrFile `
        -PassThru `
        -WindowStyle Hidden

    Write-Host "$Name started: PID $($process.Id)"
    return $process
}

function Wait-TcpPort {
    param(
        [Parameter(Mandatory)] [string]$HostName,
        [Parameter(Mandatory)] [int]$Port,
        [int]$TimeoutSeconds = 45
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $client = $null
        try {
            $client = [System.Net.Sockets.TcpClient]::new()
            $asyncResult = $client.BeginConnect($HostName, $Port, $null, $null)
            if ($asyncResult.AsyncWaitHandle.WaitOne(500) -and $client.Connected) {
                $client.Close()
                return
            }
        } catch {
            # Retry until timeout.
        } finally {
            if ($client) { $client.Close() }
        }
        Start-Sleep -Milliseconds 500
    }

    throw "Timed out waiting for ${HostName}:$Port"
}

function Wait-ApiHealth {
    param([int]$TimeoutSeconds = 45)

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $url = "http://$HostAddress`:$ApiPort/health"
    while ((Get-Date) -lt $deadline) {
        try {
            $result = Invoke-RestMethod -Uri $url -TimeoutSec 2
            if ($result.status -eq "ok") { return $result }
        } catch {
            # Retry until timeout.
        }
        Start-Sleep -Milliseconds 500
    }

    throw "Timed out waiting for API health at $url"
}

function Wait-ApiReady {
    param([int]$TimeoutSeconds = 60)

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $url = "http://$HostAddress`:$ApiPort/ready"
    $last = $null
    while ((Get-Date) -lt $deadline) {
        try {
            $result = Invoke-RestMethod -Uri $url -TimeoutSec 3
            $last = $result
            if (
                $result.status -eq "ready" -and
                $result.checks.sqlite.status -eq "ok" -and
                $result.checks.temporal.status -eq "ok" -and
                $result.checks.worker.status -eq "ok"
            ) {
                return $result
            }
        } catch {
            $last = $_.Exception.Message
        }
        Start-Sleep -Seconds 1
    }

    $detail = if ($last -is [string]) { $last } else { $last | ConvertTo-Json -Depth 10 }
    throw "Timed out waiting for API readiness at $url. Last result: $detail"
}

Stop-ProjectRuntime

$temporalCommand = "`$env:TEMPORAL_HOME='$TemporalHome'; temporal server start-dev --ip $HostAddress"
$workerCommand = "`$env:SQLITE_PATH='$SqlitePath'; python -m app.temporal_app.worker"
$apiCommand = "`$env:SQLITE_PATH='$SqlitePath'; `$env:DIAGNOSTICS_LOG_DIR='$DiagnosticsLogDir'; python -m uvicorn app.main:app --host $HostAddress --port $ApiPort"

$temporalProcess = Start-DetachedService `
    -Name "Temporal dev server" `
    -Command $temporalCommand `
    -OutFile (Join-Path $LogDir "temporal.out.log") `
    -ErrFile (Join-Path $LogDir "temporal.err.log")

Wait-TcpPort -HostName $HostAddress -Port 7233

$workerProcess = Start-DetachedService `
    -Name "Temporal worker" `
    -Command $workerCommand `
    -OutFile (Join-Path $LogDir "worker.out.log") `
    -ErrFile (Join-Path $LogDir "worker.err.log")

$apiProcess = Start-DetachedService `
    -Name "FastAPI / Uvicorn" `
    -Command $apiCommand `
    -OutFile (Join-Path $LogDir "api.out.log") `
    -ErrFile (Join-Path $LogDir "api.err.log")

if (-not $SkipVerify) {
    Wait-ApiHealth | Out-Null
    $ready = Wait-ApiReady

    Write-Host "Verification passed."
    Write-Host "API: http://$HostAddress`:$ApiPort"
    Write-Host "UI: http://$HostAddress`:$ApiPort/ui#/overview"
    Write-Host "Temporal UI: http://localhost:8233"
    Write-Host "Ready: $($ready.status)"
    Write-Host "SQLite: $($ready.checks.sqlite.status)"
    Write-Host "Temporal: $($ready.checks.temporal.status)"
    Write-Host "Worker: $($ready.checks.worker.status)"
}

Write-Host "Logs: $LogDir"
Write-Host "Service PIDs: temporal=$($temporalProcess.Id), worker=$($workerProcess.Id), api=$($apiProcess.Id)"
