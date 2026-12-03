param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [switch]$KeepNeo4j
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$runtimeDirectory = Join-Path $projectRoot ".runtime"
$stateFile = Join-Path $runtimeDirectory "services.json"

function Get-ListenerProcessId {
    param([int]$PortNumber)

    $connection = Get-NetTCPConnection -LocalPort $PortNumber -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($connection) {
        return [int]$connection.OwningProcess
    }

    $netstatMatch = netstat -ano -p tcp |
        Select-String -Pattern (":$PortNumber\s+.*LISTENING\s+(\d+)\s*$") |
        Select-Object -First 1
    if ($netstatMatch) {
        return [int]$netstatMatch.Matches[0].Groups[1].Value
    }
    return $null
}

function Test-TcpPort {
    param(
        [string]$ComputerName,
        [int]$PortNumber,
        [int]$TimeoutMilliseconds = 800
    )

    if ($ComputerName -eq "localhost") {
        if (Test-TcpPort -ComputerName "127.0.0.1" -PortNumber $PortNumber -TimeoutMilliseconds $TimeoutMilliseconds) {
            return $true
        }
        $ComputerName = "::1"
    }
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $connection = $client.BeginConnect($ComputerName, $PortNumber, $null, $null)
        if (-not $connection.AsyncWaitHandle.WaitOne($TimeoutMilliseconds, $false)) {
            return $false
        }
        $client.EndConnect($connection)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-BackendProject {
    try {
        $healthResult = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/health" -TimeoutSec 2
        return $healthResult.status -eq "ok"
    } catch {
        return $false
    }
}

function Test-FrontendProject {
    try {
        $homeResult = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$FrontendPort/home.html" -TimeoutSec 2
        return $homeResult.StatusCode -eq 200 -and $homeResult.Content.Contains("fotile-enter-app")
    } catch {
        return $false
    }
}

function Invoke-Neo4jStop {
    param($Neo4jState)

    if (-not $Neo4jState -or -not $Neo4jState.startedByLauncher) {
        Write-Host "Neo4j was not started by this launcher and will be left running." -ForegroundColor DarkGreen
        return
    }

    $neo4jHost = if ($Neo4jState.host) { [string]$Neo4jState.host } else { "localhost" }
    $neo4jPort = if ($Neo4jState.port) { [int]$Neo4jState.port } else { 7687 }
    if (-not (Test-TcpPort -ComputerName $neo4jHost -PortNumber $neo4jPort)) {
        Write-Host "Neo4j is already stopped." -ForegroundColor DarkGreen
        return
    }

    Write-Host "Stopping Neo4j database..." -ForegroundColor Cyan
    if ($Neo4jState.mode -eq "service" -and $Neo4jState.serviceName) {
        try {
            Stop-Service -Name ([string]$Neo4jState.serviceName) -ErrorAction Stop
        } catch {
            throw "Neo4j service could not be stopped. Run the launcher as Administrator or check the service: $($_.Exception.Message)"
        }
    } elseif ($Neo4jState.mode -eq "command" -and $Neo4jState.commandPath) {
        $commandPath = [string]$Neo4jState.commandPath
        if (-not (Test-Path -LiteralPath $commandPath)) {
            throw "The saved Neo4j launcher no longer exists: $commandPath"
        }
        & $commandPath stop
        if ($LASTEXITCODE -ne 0) {
            throw "Neo4j stop command failed with exit code $LASTEXITCODE."
        }
    } elseif ($Neo4jState.mode -eq "console") {
        $currentDatabaseProcessId = Get-ListenerProcessId -PortNumber $neo4jPort
        $recordedDatabaseProcessId = if ($Neo4jState.processId) { [int]$Neo4jState.processId } else { $null }
        if ($currentDatabaseProcessId -and $recordedDatabaseProcessId -and $currentDatabaseProcessId -eq $recordedDatabaseProcessId) {
            $treeStopAttempted = $false
            if ($Neo4jState.consoleLauncherProcessId -and (Get-Process -Id ([int]$Neo4jState.consoleLauncherProcessId) -ErrorAction SilentlyContinue)) {
                try {
                    & taskkill.exe /PID ([int]$Neo4jState.consoleLauncherProcessId) /T /F 2>&1 | Out-Null
                    $treeStopAttempted = $true
                } catch {
                    Write-Verbose "Neo4j console process tree changed while it was being stopped."
                }
            }
            if (-not $treeStopAttempted -and (Get-Process -Id $recordedDatabaseProcessId -ErrorAction SilentlyContinue)) {
                Stop-Process -Id $recordedDatabaseProcessId -Force -ErrorAction SilentlyContinue
            }

            $consoleStopDeadline = [DateTime]::UtcNow.AddSeconds(12)
            do {
                if (-not (Test-TcpPort -ComputerName $neo4jHost -PortNumber $neo4jPort)) { break }
                Start-Sleep -Milliseconds 400
            } while ([DateTime]::UtcNow -lt $consoleStopDeadline)

            if (Test-TcpPort -ComputerName $neo4jHost -PortNumber $neo4jPort) {
                Stop-Process -Id $recordedDatabaseProcessId -Force -ErrorAction SilentlyContinue
            }
        } elseif ($currentDatabaseProcessId) {
            throw "Neo4j port $neo4jPort is now owned by an unrecognized process and was left untouched."
        }
        if ($Neo4jState.consoleLauncherProcessId) {
            Stop-Process -Id ([int]$Neo4jState.consoleLauncherProcessId) -Force -ErrorAction SilentlyContinue
        }
    } else {
        throw "The saved Neo4j startup mode is not supported: $($Neo4jState.mode)"
    }

    $stopDeadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        if (-not (Test-TcpPort -ComputerName $neo4jHost -PortNumber $neo4jPort)) {
            Write-Host "Neo4j is stopped." -ForegroundColor Green
            return
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $stopDeadline)

    throw "Neo4j did not stop within 45 seconds."
}

$serviceState = $null
if (Test-Path -LiteralPath $stateFile) {
    try {
        $serviceState = Get-Content -Raw -Encoding UTF8 -LiteralPath $stateFile | ConvertFrom-Json
        if ($serviceState.backendPort) { $BackendPort = [int]$serviceState.backendPort }
        if ($serviceState.frontendPort) { $FrontendPort = [int]$serviceState.frontendPort }
    } catch {
        Write-Warning "The runtime state file is unreadable. Web services will be identified by project endpoints; Neo4j will be left untouched."
    }
}
if ($serviceState -and $serviceState.projectRoot -and
    -not [string]::Equals([string]$serviceState.projectRoot, $projectRoot, [StringComparison]::OrdinalIgnoreCase)) {
    Write-Warning "The runtime state belongs to another copied project location and will be ignored."
    $serviceState = $null
}

$backendListenerProcessId = Get-ListenerProcessId -PortNumber $BackendPort
$frontendListenerProcessId = Get-ListenerProcessId -PortNumber $FrontendPort
$stopTargets = @()

if ($backendListenerProcessId) {
    $recordedBackendMatches = $serviceState -and $serviceState.backendProcessId -and
        ([int]$serviceState.backendProcessId -eq $backendListenerProcessId)
    if ($recordedBackendMatches -or (Test-BackendProject)) {
        $stopTargets += [pscustomobject]@{ Name = "backend"; ProcessId = $backendListenerProcessId; Port = $BackendPort }
    } else {
        Write-Warning "Port $BackendPort is not an identified project backend and was left untouched."
    }
}

if ($frontendListenerProcessId) {
    $recordedFrontendMatches = $serviceState -and $serviceState.frontendProcessId -and
        ([int]$serviceState.frontendProcessId -eq $frontendListenerProcessId)
    if ($recordedFrontendMatches -or (Test-FrontendProject)) {
        $stopTargets += [pscustomobject]@{ Name = "frontend"; ProcessId = $frontendListenerProcessId; Port = $FrontendPort }
    } else {
        Write-Warning "Port $FrontendPort is not an identified project frontend and was left untouched."
    }
}

if ($stopTargets.Count -eq 0) {
    Write-Host "The web application is already stopped." -ForegroundColor DarkGreen
} else {
    foreach ($serviceTarget in $stopTargets) {
        Write-Host "Stopping $($serviceTarget.Name) service on port $($serviceTarget.Port)..." -ForegroundColor Cyan
        Stop-Process -Id $serviceTarget.ProcessId -Force -ErrorAction SilentlyContinue
    }

    $stopDeadline = [DateTime]::UtcNow.AddSeconds(12)
    do {
        $backendStillListening = Get-ListenerProcessId -PortNumber $BackendPort
        $frontendStillListening = Get-ListenerProcessId -PortNumber $FrontendPort
        if (-not $backendStillListening -and -not $frontendStillListening) { break }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $stopDeadline)

    if ((Get-ListenerProcessId -PortNumber $BackendPort) -or (Get-ListenerProcessId -PortNumber $FrontendPort)) {
        throw "Some web services did not stop. Check ports $BackendPort and $FrontendPort."
    }
    Write-Host "Frontend and backend are stopped." -ForegroundColor Green
}

if ($KeepNeo4j) {
    Write-Host "Neo4j was kept running for deployment reuse." -ForegroundColor DarkGreen
} elseif ($serviceState -and $serviceState.neo4j) {
    Invoke-Neo4jStop -Neo4jState $serviceState.neo4j
} else {
    Write-Host "No launcher-owned Neo4j state was found; Neo4j was left untouched." -ForegroundColor DarkGreen
}

if (Test-Path -LiteralPath $stateFile) {
    Remove-Item -LiteralPath $stateFile -Force
}

Write-Host "Fotile Dietary Planning System is fully stopped." -ForegroundColor Green
