param(
    [string]$ListenAddress = "0.0.0.0",
    [int]$Port = 5173,
    [int]$BackendPort = 8000
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $projectRoot ".venv\Scripts\python.exe"
$frontendBuild = Join-Path $projectRoot "frontend\build"
$serverScript = Join-Path $PSScriptRoot "serve_frontend.py"

if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw "The project Python environment is missing. Run scripts\bootstrap.ps1 first."
}
if (-not (Test-Path -LiteralPath (Join-Path $frontendBuild "index.html"))) {
    throw "The frontend production build is missing. Run scripts\bootstrap.ps1 -ForceFrontendBuild."
}
if (-not (Test-Path -LiteralPath $serverScript)) {
    throw "The portable frontend server is missing: $serverScript"
}

Set-Location $projectRoot
& $pythonExecutable $serverScript --directory $frontendBuild --host $ListenAddress --port $Port --backend-port $BackendPort
