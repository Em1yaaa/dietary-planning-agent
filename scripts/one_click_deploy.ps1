param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$Neo4jHome = "",
    [switch]$IncludeDevDependencies,
    [switch]$NoBrowser,
    [switch]$SkipStart
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$bootstrapScript = Join-Path $PSScriptRoot "bootstrap.ps1"
$startScript = Join-Path $PSScriptRoot "one_click_start.ps1"
$stopScript = Join-Path $PSScriptRoot "one_click_stop.ps1"
$runtimeDirectory = Join-Path $projectRoot ".runtime"
$pythonExecutable = Join-Path $projectRoot ".venv\Scripts\python.exe"

function Get-ListenerProcessId {
    param([int]$PortNumber)

    $connection = Get-NetTCPConnection -LocalPort $PortNumber -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($connection) { return [int]$connection.OwningProcess }

    $match = netstat -ano -p tcp |
        Select-String -Pattern (":$PortNumber\s+.*LISTENING\s+(\d+)\s*$") |
        Select-Object -First 1
    if ($match) { return [int]$match.Matches[0].Groups[1].Value }
    return $null
}

function Assert-ProjectLayout {
    $requiredPaths = @(
        "app", "frontend", "scripts", "data", "requirements.txt", "pyproject.toml",
        ".env.example", "scripts\bootstrap.ps1", "scripts\one_click_start.ps1",
        "scripts\one_click_stop.ps1"
    )
    $missing = foreach ($relativePath in $requiredPaths) {
        if (-not (Test-Path -LiteralPath (Join-Path $projectRoot $relativePath))) { $relativePath }
    }
    if ($missing) {
        throw "The project copy is incomplete. Missing: $($missing -join ', ')"
    }
}

function Assert-PortAvailable {
    param([int]$PortNumber, [string]$ServiceName)

    $processId = Get-ListenerProcessId -PortNumber $PortNumber
    if (-not $processId) { return }
    $processInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $processId" -ErrorAction SilentlyContinue
    $commandLine = if ($processInfo -and $processInfo.CommandLine) { [string]$processInfo.CommandLine } else { "unavailable" }
    throw "$ServiceName port $PortNumber is still occupied by PID $processId. Command: $commandLine"
}

Set-Location $projectRoot
New-Item -ItemType Directory -Path $runtimeDirectory -Force | Out-Null

Write-Host "" 
Write-Host "Fotile Dietary Planning - server deployment" -ForegroundColor Green
Write-Host "Project: $projectRoot"
Write-Host "This operation keeps .env, application data, uploaded images and Neo4j data." -ForegroundColor DarkCyan
Assert-ProjectLayout

Write-Host "[1/6] Stopping the previous web services..." -ForegroundColor Cyan
& $stopScript -BackendPort $BackendPort -FrontendPort $FrontendPort -KeepNeo4j
if ($LASTEXITCODE -ne 0) { throw "The previous web services could not be stopped." }
Assert-PortAvailable -PortNumber $BackendPort -ServiceName "Backend"
Assert-PortAvailable -PortNumber $FrontendPort -ServiceName "Frontend"

Write-Host "[2/6] Checking environment configuration..." -ForegroundColor Cyan
$environmentFile = Join-Path $projectRoot ".env"
$localEnvironmentFile = Join-Path $projectRoot ".env.local"
if (-not (Test-Path -LiteralPath $environmentFile) -and -not (Test-Path -LiteralPath $localEnvironmentFile)) {
    Copy-Item -LiteralPath (Join-Path $projectRoot ".env.example") -Destination $environmentFile
    Write-Host "A new .env file was created. Fill in the Qwen key and Neo4j password, save it, then close Notepad." -ForegroundColor Yellow
    $notepad = Get-Command notepad.exe -ErrorAction SilentlyContinue
    if ($notepad) {
        Start-Process -FilePath $notepad.Source -ArgumentList @($environmentFile) -Wait
    }
} else {
    Write-Host "Existing environment configuration was preserved." -ForegroundColor DarkGreen
}

Write-Host "[3/6] Creating or repairing the server Python environment..." -ForegroundColor Cyan
& $bootstrapScript -ForcePythonInstall
if ($LASTEXITCODE -ne 0) { throw "Runtime initialization failed." }
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw "The server virtual environment was not created: $pythonExecutable"
}

if ($IncludeDevDependencies) {
    Write-Host "Installing optional test dependencies..." -ForegroundColor Cyan
    & $pythonExecutable -m pip install --disable-pip-version-check -e "${projectRoot}[dev]"
    if ($LASTEXITCODE -ne 0) { throw "Development dependency installation failed." }
}

Write-Host "[4/6] Verifying Python, OR-Tools and Neo4j driver..." -ForegroundColor Cyan
& $pythonExecutable -c "import sys; assert sys.version_info >= (3, 11); print('Python:', sys.version.split()[0])"
if ($LASTEXITCODE -ne 0) { throw "Python 3.11 or later is required." }
& $pythonExecutable -c "from ortools.sat.python import cp_model; print('OR-Tools: OK')"
if ($LASTEXITCODE -ne 0) { throw "OR-Tools could not load. Install the Microsoft Visual C++ runtime and deploy again." }
& $pythonExecutable -c "import neo4j; print('Neo4j driver:', neo4j.__version__)"
if ($LASTEXITCODE -ne 0) { throw "The Neo4j Python driver could not load." }

Write-Host "[5/6] Recording deployment state..." -ForegroundColor Cyan
$deploymentState = [ordered]@{
    projectRoot = $projectRoot
    deployedAt = (Get-Date).ToString("o")
    computerName = $env:COMPUTERNAME
    backendPort = $BackendPort
    frontendPort = $FrontendPort
    python = (& $pythonExecutable -c "import sys; print(sys.version.split()[0])" | Select-Object -Last 1)
}
$deploymentState | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $runtimeDirectory "deployment.json") -Encoding UTF8

if ($SkipStart) {
    Write-Host "[6/6] Deployment completed. Services were not started because -SkipStart was used." -ForegroundColor Green
    exit 0
}

Write-Host "[6/6] Starting Neo4j, backend and frontend..." -ForegroundColor Cyan
$startParameters = @{
    BackendPort = $BackendPort
    FrontendPort = $FrontendPort
}
if (-not [string]::IsNullOrWhiteSpace($Neo4jHome)) { $startParameters.Neo4jHome = $Neo4jHome }
if ($NoBrowser) { $startParameters.NoBrowser = $true }
& $startScript @startParameters
if ($LASTEXITCODE -ne 0) { throw "Deployment succeeded, but service startup failed. Check .runtime\logs." }

Write-Host "Deployment and startup completed successfully." -ForegroundColor Green
