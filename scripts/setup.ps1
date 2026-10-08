param([switch]$SkipEvaluation)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

& (Join-Path $PSScriptRoot "bootstrap.ps1") -ForcePythonInstall -ForceFrontendBuild
if ($LASTEXITCODE -ne 0) { throw "Portable runtime initialization failed." }

if (-not $SkipEvaluation) {
    & .\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -e ".[dev]"
    if ($LASTEXITCODE -ne 0) { throw "Development dependency installation failed." }
    & .\.venv\Scripts\python.exe -m evaluation.harness.run
    if ($LASTEXITCODE -ne 0) { throw "Evaluation harness failed." }
}
Write-Host "Setup complete: portable runtime and frontend production build passed." -ForegroundColor Green
