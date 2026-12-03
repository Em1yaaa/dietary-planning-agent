param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$Neo4jHome = "",
    [int]$Neo4jTimeoutSeconds = 90,
    [switch]$NoBrowser,
    [string]$ReloadModel = "",
    [string]$ModelPlatform = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$runtimeDirectory = Join-Path $projectRoot ".runtime"
$logDirectory = Join-Path $runtimeDirectory "logs"
$stateFile = Join-Path $runtimeDirectory "services.json"
$pythonExecutable = Join-Path $projectRoot ".venv\Scripts\python.exe"
$frontendDirectory = Join-Path $projectRoot "frontend"
$frontendBuildDirectory = Join-Path $frontendDirectory "build"
$bootstrapScript = Join-Path $PSScriptRoot "bootstrap.ps1"
$backendScript = Join-Path $PSScriptRoot "start.ps1"
$frontendScript = Join-Path $PSScriptRoot "start_frontend.ps1"
$neo4jConsoleScript = Join-Path $PSScriptRoot "start_neo4j_console.ps1"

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

    # Neo4j may listen only on IPv4 while localhost resolves to IPv6 first.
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

function Get-DotEnvValue {
    param([string]$Name)

    foreach ($fileName in @(".env.local", ".env")) {
        $envFile = Join-Path $projectRoot $fileName
        if (-not (Test-Path -LiteralPath $envFile)) { continue }
        $escapedName = [regex]::Escape($Name)
        $line = Get-Content -LiteralPath $envFile |
            Where-Object { $_ -match "^\s*$escapedName\s*=" } |
            Select-Object -Last 1
        if ($line) {
            return (($line -split "=", 2)[1]).Trim().Trim('"').Trim("'")
        }
    }
    return $null
}

function Get-Neo4jEndpoint {
    $configuredUri = Get-DotEnvValue -Name "NEO4J_URI"
    if (-not $configuredUri) {
        return [pscustomobject]@{ Uri = "bolt://localhost:7687"; Host = "localhost"; Port = 7687; IsLocal = $true }
    }

    try {
        $parsedUri = [Uri]$configuredUri
        $boltPort = if ($parsedUri.Port -gt 0) { $parsedUri.Port } else { 7687 }
        $localHosts = @("localhost", "127.0.0.1", "::1", "[::1]")
        return [pscustomobject]@{
            Uri = $configuredUri
            Host = $parsedUri.Host
            Port = $boltPort
            IsLocal = $localHosts -contains $parsedUri.Host.ToLowerInvariant()
        }
    } catch {
        throw "NEO4J_URI in .env is invalid: $configuredUri"
    }
}

function Get-Neo4jService {
    return Get-Service -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match "neo4j" -or $_.DisplayName -match "neo4j" } |
        Sort-Object @{ Expression = { if ($_.Status -eq "Running") { 0 } else { 1 } } }, Name |
        Select-Object -First 1
}

function Resolve-ProjectPathCandidate {
    param([string]$CandidatePath)

    if ([string]::IsNullOrWhiteSpace($CandidatePath)) { return $null }
    $trimmed = $CandidatePath.Trim().Trim('"').Trim("'")
    if ([string]::IsNullOrWhiteSpace($trimmed)) { return $null }

    $pathsToTry = New-Object System.Collections.Generic.List[string]
    if ([System.IO.Path]::IsPathRooted($trimmed)) {
        $pathsToTry.Add($trimmed)
        if ($trimmed -match '[\\/]\.runtime[\\/]tools[\\/](.+)$') {
            $pathsToTry.Add([System.IO.Path]::Combine($runtimeDirectory, "tools", $Matches[1]))
        }
    } else {
        $pathsToTry.Add([System.IO.Path]::Combine($projectRoot, $trimmed))
    }

    foreach ($candidate in ($pathsToTry | Select-Object -Unique)) {
        try {
            if (Test-Path -LiteralPath $candidate) {
                return (Resolve-Path -LiteralPath $candidate).Path
            }
        } catch {
            continue
        }
    }
    return $null
}

function Get-BundledToolDirectories {
    param([string]$Pattern)

    $toolsDirectory = Join-Path $runtimeDirectory "tools"
    if (-not (Test-Path -LiteralPath $toolsDirectory)) { return @() }
    return @(Get-ChildItem -LiteralPath $toolsDirectory -Directory -Filter $Pattern -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        Select-Object -ExpandProperty FullName)
}

function Get-JavaHomePath {
    $configuredJavaHome = Resolve-ProjectPathCandidate -CandidatePath (Get-DotEnvValue -Name "JAVA_HOME")
    if ($configuredJavaHome) { return $configuredJavaHome }

    foreach ($bundledJdk in (Get-BundledToolDirectories -Pattern "jdk*")) {
        $javaExe = [System.IO.Path]::Combine($bundledJdk, "bin", "java.exe")
        if (Test-Path -LiteralPath $javaExe) { return $bundledJdk }
    }

    $envJavaHome = Resolve-ProjectPathCandidate -CandidatePath $env:JAVA_HOME
    if ($envJavaHome) { return $envJavaHome }
    return $null
}

function Get-Neo4jCommandPath {
    $candidatePaths = New-Object System.Collections.Generic.List[string]
    $candidateHomes = New-Object System.Collections.Generic.List[string]

    foreach ($rawHome in @($Neo4jHome, (Get-DotEnvValue -Name "NEO4J_HOME"))) {
        $resolvedHome = Resolve-ProjectPathCandidate -CandidatePath $rawHome
        if ($resolvedHome) { $candidateHomes.Add($resolvedHome) }
    }
    foreach ($bundledNeo4j in (Get-BundledToolDirectories -Pattern "neo4j*")) {
        $candidateHomes.Add($bundledNeo4j)
    }
    $envNeo4jHome = Resolve-ProjectPathCandidate -CandidatePath $env:NEO4J_HOME
    if ($envNeo4jHome) { $candidateHomes.Add($envNeo4jHome) }

    foreach ($homePath in ($candidateHomes | Select-Object -Unique)) {
        $candidatePaths.Add([System.IO.Path]::Combine($homePath, "bin", "neo4j.ps1"))
        $candidatePaths.Add([System.IO.Path]::Combine($homePath, "bin", "neo4j.bat"))
    }

    $pathCommand = Get-Command neo4j -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pathCommand -and $pathCommand.Path) {
        $candidatePaths.Add($pathCommand.Path)
    }

    if ($env:ProgramFiles) {
        $programFilesNeo4j = [System.IO.Path]::Combine($env:ProgramFiles, "Neo4j")
        if (Test-Path -LiteralPath $programFilesNeo4j) {
            Get-ChildItem -LiteralPath $programFilesNeo4j -Directory -ErrorAction SilentlyContinue | ForEach-Object {
                $candidatePaths.Add([System.IO.Path]::Combine($_.FullName, "bin", "neo4j.ps1"))
                $candidatePaths.Add([System.IO.Path]::Combine($_.FullName, "bin", "neo4j.bat"))
            }
        }
    }

    return $candidatePaths |
        Where-Object {
            try { Test-Path -LiteralPath $_ } catch { $false }
        } |
        Select-Object -Unique -First 1
}

function Invoke-Neo4jCommand {
    param(
        [string]$CommandPath,
        [ValidateSet("start", "stop", "status")]
        [string]$Action
    )

    & $CommandPath $Action
    if ($LASTEXITCODE -ne 0) {
        throw "Neo4j command failed with exit code $LASTEXITCODE`: $Action"
    }
}

function Test-BackendReady {
    try {
        $healthResult = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/health" -TimeoutSec 2
        return $healthResult.status -eq "ok" -and
            $healthResult.feature_family_health -eq $true -and
            $healthResult.api_release -eq "competition-2026-10-08"
    } catch {
        return $false
    }
}

function Test-FrontendReady {
    try {
        $homeResult = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$FrontendPort/home.html" -TimeoutSec 2
        $apiResult = Invoke-RestMethod -Uri "http://127.0.0.1:$FrontendPort/v1/evaluation/health" -TimeoutSec 2
        return $homeResult.StatusCode -eq 200 -and $homeResult.Content.Contains("fotile-enter-app") -and
            $apiResult.api_release -eq "competition-2026-10-08"
    } catch {
        return $false
    }
}

function Stop-NewService {
    param([int]$PortNumber)

    $listenerProcessId = Get-ListenerProcessId -PortNumber $PortNumber
    if ($listenerProcessId) {
        Stop-Process -Id $listenerProcessId -Force -ErrorAction SilentlyContinue
    }
}

function Stop-OwnedNeo4j {
    param(
        [string]$Mode,
        [string]$CommandPath,
        [string]$ServiceName,
        [Nullable[int]]$ConsoleLauncherProcessId,
        [Nullable[int]]$DatabaseProcessId
    )

    try {
        if ($Mode -eq "service" -and $ServiceName) {
            Stop-Service -Name $ServiceName -ErrorAction Stop
        } elseif ($Mode -eq "command" -and $CommandPath) {
            Invoke-Neo4jCommand -CommandPath $CommandPath -Action "stop"
        } elseif ($Mode -eq "console") {
            if ($ConsoleLauncherProcessId) {
                try {
                    & taskkill.exe /PID $ConsoleLauncherProcessId /T /F 2>&1 | Out-Null
                } catch {
                    Write-Verbose "Neo4j console process tree had already changed during rollback."
                }
            }
            Start-Sleep -Milliseconds 750
            if ($DatabaseProcessId -and (Get-Process -Id $DatabaseProcessId -ErrorAction SilentlyContinue)) {
                Stop-Process -Id $DatabaseProcessId -Force -ErrorAction SilentlyContinue
            }
        }
    } catch {
        Write-Warning "Neo4j rollback failed: $($_.Exception.Message)"
    }
}

Set-Location $projectRoot
if ($ReloadModel) {
    if (-not (Test-Path -LiteralPath $stateFile)) {
        Write-Host "Preset saved. It takes effect on the next project start."
        return
    }
    $owned = Get-Content -Raw -Encoding UTF8 -LiteralPath $stateFile | ConvertFrom-Json
    if ($owned.projectRoot -ne $projectRoot) {
        Write-Host "Preset saved for this copy of the project."
        return
    }
    $BackendPort = [int]$owned.backendPort
    $FrontendPort = [int]$owned.frontendPort
    $listener = Get-ListenerProcessId -PortNumber $BackendPort
    if (-not $listener) {
        Write-Host "Backend is stopped. Preset saved for the next start."
        return
    }
    if ($listener -ne $owned.backendProcessId) {
        throw "Backend ownership changed. Use the project launcher to restart the backend."
    }
}
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null

if (-not (Test-Path -LiteralPath (Join-Path $projectRoot ".env")) -and
    -not (Test-Path -LiteralPath (Join-Path $projectRoot ".env.local"))) {
    $exampleEnvironment = Join-Path $projectRoot ".env.example"
    if (-not (Test-Path -LiteralPath $exampleEnvironment)) {
        throw "No environment configuration or .env.example file was found."
    }
    Copy-Item -LiteralPath $exampleEnvironment -Destination (Join-Path $projectRoot ".env.local")
    Write-Warning "Created .env.local from .env.example. Add the real Qwen API key and Neo4j password for full functionality."
}
if (-not (Test-Path -LiteralPath $bootstrapScript)) {
    throw "Portable bootstrap script is missing: $bootstrapScript"
}
Write-Host "Checking location-specific runtime dependencies..." -ForegroundColor Cyan
& $bootstrapScript
if ($LASTEXITCODE -ne 0) {
    throw "Portable runtime initialization failed."
}
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw "Python virtual environment initialization did not produce $pythonExecutable"
}
if (-not (Test-Path -LiteralPath (Join-Path $frontendBuildDirectory "home.html"))) {
    throw "Frontend production files are incomplete after initialization."
}
if (-not (Test-Path -LiteralPath $frontendScript)) {
    throw "Frontend launcher is missing: $frontendScript"
}
if (-not (Test-Path -LiteralPath $backendScript)) {
    throw "Backend launcher is missing: $backendScript"
}

$previousState = $null
if (Test-Path -LiteralPath $stateFile) {
    try {
        $previousState = Get-Content -Raw -Encoding UTF8 -LiteralPath $stateFile | ConvertFrom-Json
    } catch {
        Write-Warning "The previous runtime state could not be read and will be replaced."
    }
}
if ($previousState -and $previousState.projectRoot -and
    -not [string]::Equals([string]$previousState.projectRoot, $projectRoot, [StringComparison]::OrdinalIgnoreCase)) {
    Write-Host "Ignoring runtime state copied from another project location." -ForegroundColor DarkYellow
    $previousState = $null
}

$neo4jEndpoint = Get-Neo4jEndpoint
$neo4jReady = Test-TcpPort -ComputerName $neo4jEndpoint.Host -PortNumber $neo4jEndpoint.Port
$neo4jStartedHere = $false
$neo4jOwnedByLauncher = $false
$neo4jMode = "external"
$neo4jCommandPath = $null
$neo4jServiceName = $null
$neo4jConsoleLauncher = $null
$neo4jConsoleLauncherProcessId = $null
$neo4jDatabaseProcessId = $null

if ($previousState -and $previousState.neo4j -and $previousState.neo4j.startedByLauncher) {
    $neo4jOwnedByLauncher = $true
    if ($previousState.neo4j.mode) { $neo4jMode = [string]$previousState.neo4j.mode }
    if ($previousState.neo4j.commandPath) { $neo4jCommandPath = [string]$previousState.neo4j.commandPath }
    if ($previousState.neo4j.serviceName) { $neo4jServiceName = [string]$previousState.neo4j.serviceName }
    if ($previousState.neo4j.consoleLauncherProcessId) { $neo4jConsoleLauncherProcessId = [int]$previousState.neo4j.consoleLauncherProcessId }
    if ($previousState.neo4j.processId) { $neo4jDatabaseProcessId = [int]$previousState.neo4j.processId }
}

$backendListenerProcessId = Get-ListenerProcessId -PortNumber $BackendPort
$frontendListenerProcessId = Get-ListenerProcessId -PortNumber $FrontendPort
$backendReady = Test-BackendReady
$frontendReady = Test-FrontendReady

if ($backendListenerProcessId -and ($ReloadModel -or -not $backendReady)) {
    $backendProcessInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $backendListenerProcessId" -ErrorAction SilentlyContinue
    $backendCommandLine = if ($backendProcessInfo) { [string]$backendProcessInfo.CommandLine } else { "" }
    $recordedBackendMatches = $previousState -and $previousState.backendProcessId -and
        ([int]$previousState.backendProcessId -eq $backendListenerProcessId) -and
        $backendCommandLine.Contains("app.api:app")
    if ($recordedBackendMatches) {
        Write-Host "Restarting the project backend..." -ForegroundColor DarkYellow
        Stop-Process -Id $backendListenerProcessId -Force -ErrorAction SilentlyContinue
        for ($attempt = 0; $attempt -lt 20; $attempt++) {
            if (-not (Get-ListenerProcessId -PortNumber $BackendPort)) { break }
            Start-Sleep -Milliseconds 250
        }
        $backendListenerProcessId = Get-ListenerProcessId -PortNumber $BackendPort
        if ($backendListenerProcessId) {
            throw "The previous backend process did not release port $BackendPort. Run the one-click stop command once, then retry."
        }
        $backendReady = $false
    } else {
        throw "Port $BackendPort is occupied by process $backendListenerProcessId, but it does not expose the current family-health API. Stop that process or use the one-click stop command."
    }
}
if ($frontendListenerProcessId -and -not $frontendReady) {
    $frontendProcessInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $frontendListenerProcessId" -ErrorAction SilentlyContinue
    $frontendCommandLine = if ($frontendProcessInfo) { [string]$frontendProcessInfo.CommandLine } else { "" }
    $recordedFrontendMatches = $previousState -and $previousState.frontendProcessId -and
        ([int]$previousState.frontendProcessId -eq $frontendListenerProcessId) -and
        $frontendCommandLine.Contains("serve_frontend.py")
    if ($recordedFrontendMatches) {
        Write-Host "Restarting the owned frontend for the evaluation API proxy..." -ForegroundColor DarkYellow
        Stop-Process -Id $frontendListenerProcessId -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
        $frontendReady = $false
    } else {
        throw "Port $FrontendPort is occupied by process $frontendListenerProcessId and is not the current project frontend."
    }
}

$runStamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backendLauncher = $null
$frontendLauncher = $null
$backendStartedHere = $false
$frontendStartedHere = $false

try {
    if ($neo4jReady) {
        Write-Host "Neo4j is already available at $($neo4jEndpoint.Host):$($neo4jEndpoint.Port); reusing it." -ForegroundColor DarkGreen
    } elseif (-not $neo4jEndpoint.IsLocal) {
        Write-Host "Waiting for remote Neo4j at $($neo4jEndpoint.Host):$($neo4jEndpoint.Port)..." -ForegroundColor Cyan
    } else {
        $neo4jService = Get-Neo4jService
        if ($neo4jService) {
            Write-Host "Starting Neo4j Windows service '$($neo4jService.Name)'..." -ForegroundColor Cyan
            try {
                Start-Service -Name $neo4jService.Name -ErrorAction Stop
            } catch {
                throw "Neo4j service '$($neo4jService.Name)' could not be started. Run the launcher as Administrator or check the service: $($_.Exception.Message)"
            }
            $neo4jMode = "service"
            $neo4jServiceName = $neo4jService.Name
        } else {
            $neo4jCommandPath = Get-Neo4jCommandPath
            if (-not $neo4jCommandPath) {
                throw "Neo4j is not running and its launcher was not found. Set NEO4J_HOME, add Neo4j\bin to PATH, or install Neo4j as a Windows service."
            }
            $resolvedNeo4jHome = Split-Path -Parent (Split-Path -Parent $neo4jCommandPath)
            if ($resolvedNeo4jHome -and (Test-Path -LiteralPath $resolvedNeo4jHome)) {
                $env:NEO4J_HOME = $resolvedNeo4jHome
            }
            $projectJavaHome = Get-JavaHomePath
            if ($projectJavaHome) {
                $env:JAVA_HOME = $projectJavaHome
                $javaBin = [System.IO.Path]::Combine($projectJavaHome, "bin")
                if ((Test-Path -LiteralPath $javaBin) -and -not ($env:PATH -like "$javaBin;*")) {
                    $env:PATH = "$javaBin;$env:PATH"
                }
            }
            $powershellExecutable = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
            if ($resolvedNeo4jHome) {
                $neo4jSystemDb = [System.IO.Path]::Combine($resolvedNeo4jHome, "data", "databases", "system")
                $configuredNeo4jPassword = Get-DotEnvValue -Name "NEO4J_PASSWORD"
                if (-not (Test-Path -LiteralPath $neo4jSystemDb) -and -not [string]::IsNullOrWhiteSpace($configuredNeo4jPassword)) {
                    $neo4jAdminPath = @(
                        [System.IO.Path]::Combine($resolvedNeo4jHome, "bin", "neo4j-admin.ps1"),
                        [System.IO.Path]::Combine($resolvedNeo4jHome, "bin", "neo4j-admin.bat")
                    ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
                    if ($neo4jAdminPath) {
                        Write-Host "Initializing Neo4j initial password from project configuration..." -ForegroundColor DarkCyan
                        $savedErrorPref = $ErrorActionPreference
                        $ErrorActionPreference = "Continue"
                        try {
                            & $neo4jAdminPath dbms set-initial-password $configuredNeo4jPassword 2>&1 | Out-Null
                        } finally {
                            $ErrorActionPreference = $savedErrorPref
                        }
                    }
                }
            }
            Write-Host "Starting Neo4j database..." -ForegroundColor Cyan
            if ($env:OS -eq "Windows_NT") {
                if (-not (Test-Path -LiteralPath $neo4jConsoleScript)) {
                    throw "The Neo4j console launcher is missing."
                }
                Write-Host "Using background console mode for the Neo4j ZIP installation." -ForegroundColor DarkCyan
                $neo4jArguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$neo4jConsoleScript`" -CommandPath `"$neo4jCommandPath`""
                $neo4jStartOptions = @{
                    FilePath = $powershellExecutable
                    ArgumentList = $neo4jArguments
                    WorkingDirectory = $projectRoot
                    WindowStyle = "Hidden"
                    RedirectStandardOutput = (Join-Path $logDirectory "neo4j-$runStamp.log")
                    RedirectStandardError = (Join-Path $logDirectory "neo4j-$runStamp.error.log")
                    PassThru = $true
                }
                $neo4jConsoleLauncher = Start-Process @neo4jStartOptions
                $neo4jConsoleLauncherProcessId = $neo4jConsoleLauncher.Id
                $neo4jMode = "console"
            } else {
                Invoke-Neo4jCommand -CommandPath $neo4jCommandPath -Action "start"
                $neo4jMode = "command"
            }
        }
        $neo4jStartedHere = $true
        $neo4jOwnedByLauncher = $true
    }

    if (-not $neo4jReady) {
        $neo4jDeadline = [DateTime]::UtcNow.AddSeconds($Neo4jTimeoutSeconds)
        do {
            $neo4jReady = Test-TcpPort -ComputerName $neo4jEndpoint.Host -PortNumber $neo4jEndpoint.Port
            if ($neo4jReady) { break }
            if ($neo4jConsoleLauncher -and $neo4jConsoleLauncher.HasExited) {
                break
            }
            Start-Sleep -Milliseconds 750
        } while ([DateTime]::UtcNow -lt $neo4jDeadline)
    }
    if (-not $neo4jReady) {
        if ($neo4jStartedHere) {
            Stop-OwnedNeo4j -Mode $neo4jMode -CommandPath $neo4jCommandPath -ServiceName $neo4jServiceName -ConsoleLauncherProcessId $neo4jConsoleLauncherProcessId -DatabaseProcessId $neo4jDatabaseProcessId
        }
        if ($neo4jConsoleLauncher -and $neo4jConsoleLauncher.HasExited) {
            throw "Neo4j exited prematurely with code $($neo4jConsoleLauncher.ExitCode). Check .runtime\logs\neo4j-$runStamp.log and neo4j-$runStamp.error.log."
        }
        throw "Neo4j did not become ready at $($neo4jEndpoint.Host):$($neo4jEndpoint.Port) within $Neo4jTimeoutSeconds seconds."
    }
    Write-Host "Neo4j is ready." -ForegroundColor Green
    if ($neo4jEndpoint.IsLocal) {
        $neo4jDatabaseProcessId = Get-ListenerProcessId -PortNumber $neo4jEndpoint.Port
    }

    $powershellExecutable = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    if (-not $backendReady) {
        Write-Host "Starting backend service..." -ForegroundColor Cyan
        $backendArguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$backendScript`" -Port $BackendPort"
        $backendStartOptions = @{
            FilePath = $powershellExecutable
            ArgumentList = $backendArguments
            WorkingDirectory = $projectRoot
            WindowStyle = "Hidden"
            RedirectStandardOutput = (Join-Path $logDirectory "backend-$runStamp.log")
            RedirectStandardError = (Join-Path $logDirectory "backend-$runStamp.error.log")
            PassThru = $true
        }
        $backendLauncher = Start-Process @backendStartOptions
        $backendStartedHere = $true
    } else {
        Write-Host "Backend is already running; reusing it." -ForegroundColor DarkGreen
    }

    if (-not $frontendReady) {
        Write-Host "Starting frontend service..." -ForegroundColor Cyan
        $frontendArguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$frontendScript`" -ListenAddress 0.0.0.0 -Port $FrontendPort -BackendPort $BackendPort"
        $frontendStartOptions = @{
            FilePath = $powershellExecutable
            ArgumentList = $frontendArguments
            WorkingDirectory = $projectRoot
            WindowStyle = "Hidden"
            RedirectStandardOutput = (Join-Path $logDirectory "frontend-$runStamp.log")
            RedirectStandardError = (Join-Path $logDirectory "frontend-$runStamp.error.log")
            PassThru = $true
        }
        $frontendLauncher = Start-Process @frontendStartOptions
        $frontendStartedHere = $true
    } else {
        Write-Host "Frontend is already running; reusing it." -ForegroundColor DarkGreen
    }

    Write-Host "Waiting for the web application to become ready..." -ForegroundColor Cyan
    $readyDeadline = [DateTime]::UtcNow.AddSeconds(60)
    do {
        $backendReady = Test-BackendReady
        $frontendReady = Test-FrontendReady
        if ($backendReady -and $frontendReady) { break }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $readyDeadline)

    if (-not $backendReady -or -not $frontendReady) {
        if ($backendStartedHere) { Stop-NewService -PortNumber $BackendPort }
        if ($frontendStartedHere) { Stop-NewService -PortNumber $FrontendPort }
        if ($neo4jStartedHere) {
            Stop-OwnedNeo4j -Mode $neo4jMode -CommandPath $neo4jCommandPath -ServiceName $neo4jServiceName -ConsoleLauncherProcessId $neo4jConsoleLauncherProcessId -DatabaseProcessId $neo4jDatabaseProcessId
        }
        throw "The web application did not become ready in 60 seconds. Check .runtime\logs."
    }

    $backendListenerProcessId = Get-ListenerProcessId -PortNumber $BackendPort
    $frontendListenerProcessId = Get-ListenerProcessId -PortNumber $FrontendPort
    $serviceState = [ordered]@{
        projectRoot = $projectRoot
        startedAt = (Get-Date).ToString("o")
        backendPort = $BackendPort
        frontendPort = $FrontendPort
        backendListenAddress = "0.0.0.0"
        frontendListenAddress = "0.0.0.0"
        backendProcessId = $backendListenerProcessId
        frontendProcessId = $frontendListenerProcessId
        backendLauncherProcessId = if ($backendLauncher) { $backendLauncher.Id } else { $null }
        frontendLauncherProcessId = if ($frontendLauncher) { $frontendLauncher.Id } elseif (
            $previousState -and $previousState.frontendProcessId -eq $frontendListenerProcessId
        ) { $previousState.frontendLauncherProcessId } else { $null }
        neo4j = [ordered]@{
            uri = $neo4jEndpoint.Uri
            host = $neo4jEndpoint.Host
            port = $neo4jEndpoint.Port
            mode = $neo4jMode
            commandPath = $neo4jCommandPath
            serviceName = $neo4jServiceName
            consoleLauncherProcessId = $neo4jConsoleLauncherProcessId
            processId = $neo4jDatabaseProcessId
            startedByLauncher = $neo4jOwnedByLauncher
        }
    }
    $serviceState | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $stateFile -Encoding UTF8

    if ($ReloadModel) {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/health" -TimeoutSec 5
        if (-not $health.llm_configured -or $health.llm_intent_model -ne $ReloadModel -or
            $health.llm_platform -ne $ModelPlatform) {
            throw "The running backend did not load the selected model. Check the local model configuration."
        }
        Write-Host "Active text model: $ModelPlatform / $ReloadModel" -ForegroundColor Green
    }

    Write-Host ""
    Write-Host "Fotile Dietary Planning System is running." -ForegroundColor Green
    Write-Host "Neo4j:    $($neo4jEndpoint.Uri)"
    Write-Host "Home:     http://127.0.0.1:$FrontendPort/"
    Write-Host "API docs: http://127.0.0.1:$BackendPort/docs"
    $networkAddresses = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -ne "127.0.0.1" -and $_.IPAddress -notlike "169.254.*" } |
        Select-Object -ExpandProperty IPAddress -Unique
    foreach ($networkAddress in $networkAddresses) {
        Write-Host "LAN home: http://$networkAddress`:$FrontendPort/"
        Write-Host "LAN API:  http://$networkAddress`:$BackendPort/docs"
    }
    Write-Host "To stop all launcher-owned services, double-click the one-click stop command."

    if (-not $NoBrowser) {
        Start-Process "http://127.0.0.1:$FrontendPort/"
    }
} catch {
    if ($backendStartedHere -and -not (Test-BackendReady)) {
        if ($backendLauncher -and -not $backendLauncher.HasExited) {
            Stop-Process -Id $backendLauncher.Id -Force -ErrorAction SilentlyContinue
        }
    }
    if ($frontendStartedHere -and -not (Test-FrontendReady)) {
        if ($frontendLauncher -and -not $frontendLauncher.HasExited) {
            Stop-Process -Id $frontendLauncher.Id -Force -ErrorAction SilentlyContinue
        }
    }
    if ($backendStartedHere) {
        Stop-NewService -PortNumber $BackendPort
    }
    if ($frontendStartedHere) {
        Stop-NewService -PortNumber $FrontendPort
    }
    if ($neo4jStartedHere) {
        Stop-OwnedNeo4j -Mode $neo4jMode -CommandPath $neo4jCommandPath -ServiceName $neo4jServiceName -ConsoleLauncherProcessId $neo4jConsoleLauncherProcessId -DatabaseProcessId $neo4jDatabaseProcessId
    }
    throw
}
