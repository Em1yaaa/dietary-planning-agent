param(
    [string]$OutputDirectory = "",
    [switch]$NoZip
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $projectRoot "dist"
} elseif (-not [IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path $projectRoot $OutputDirectory
}
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null

Write-Host "Refreshing the production frontend before packaging..." -ForegroundColor Cyan
& (Join-Path $PSScriptRoot "bootstrap.ps1") -ForceFrontendBuild
if ($LASTEXITCODE -ne 0) { throw "The portable runtime check failed." }

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$packageName = "Fotile-Dietary-Portable-$stamp"
$stageRoot = Join-Path $OutputDirectory $packageName
New-Item -ItemType Directory -Path $stageRoot -Force | Out-Null

function Copy-ProjectTree {
    param([string]$RelativePath)
    $sourceRoot = Join-Path $projectRoot $RelativePath
    if (-not (Test-Path -LiteralPath $sourceRoot)) { return }
    Get-ChildItem -LiteralPath $sourceRoot -Recurse -File -Force |
        Where-Object {
            $_.FullName -notmatch "[\\/](?:__pycache__|node_modules|\.runtime|\.venv|\.pytest_cache|\.mypy_cache|\.ruff_cache)[\\/]" -and
            $_.Extension -notin @(".pyc", ".pyo")
        } |
        ForEach-Object {
            $relativeFile = $_.FullName.Substring($projectRoot.Length).TrimStart([char[]]@('\', '/'))
            $targetFile = Join-Path $stageRoot $relativeFile
            New-Item -ItemType Directory -Path (Split-Path -Parent $targetFile) -Force | Out-Null
            Copy-Item -LiteralPath $_.FullName -Destination $targetFile -Force
        }
}

$referenceDirectoryName = -join @([char]21442, [char]32771, [char]36164, [char]26009)
foreach ($directory in @("app", "evaluation", "scripts", "tests", "output\pdf", "output\api", "frontend\src", "frontend\public", "frontend\build", "data\indexes")) {
    Copy-ProjectTree -RelativePath $directory
}

# Runtime datasets and the competition brief live at the reference root.
# Historical submissions are kept separately from portable releases.
$referenceSource = Join-Path $projectRoot $referenceDirectoryName
$referenceTarget = Join-Path $stageRoot $referenceDirectoryName
New-Item -ItemType Directory -Path $referenceTarget -Force | Out-Null
Get-ChildItem -LiteralPath $referenceSource -File | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $referenceTarget -Force
}

foreach ($file in @(
    ".env.example", ".gitignore", "pyproject.toml", "requirements.txt", "README.md",
    "docs\competition-api.md", "docs\competition-technical-plan.md", "docs\competition-verification.md",
    "frontend\index.html", "frontend\package.json", "frontend\pnpm-lock.yaml",
    "frontend\tsconfig.json", "frontend\vite.config.ts", "frontend\.env.example"
)) {
    $sourceFile = Join-Path $projectRoot $file
    if (-not (Test-Path -LiteralPath $sourceFile)) { continue }
    $targetFile = Join-Path $stageRoot $file
    New-Item -ItemType Directory -Path (Split-Path -Parent $targetFile) -Force | Out-Null
    Copy-Item -LiteralPath $sourceFile -Destination $targetFile -Force
}
Get-ChildItem -LiteralPath $projectRoot -Filter "*.cmd" -File | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $stageRoot $_.Name) -Force
}

New-Item -ItemType Directory -Path (Join-Path $stageRoot "data") -Force | Out-Null
$instructions = @"
Fotile Dietary Planning - Portable Deployment

1. Copy or extract this entire folder to any location on Windows Server.
2. Restore the server's .env.local (recommended) or .env, data\fotile_product.db, data\evaluation_sessions.db and health report files when updating an existing installation.
3. On a new server, copy .env.example to .env.local and fill in the Qwen API key, Neo4j password, and initial account passwords.
4. Install Python 3.11+. Node.js 20+ is required only when frontend\build must be regenerated.
5. Install Neo4j as a Windows service or set NEO4J_HOME.
6. Double-click the one-click start CMD file. The first run creates a location-specific .venv and installs backend dependencies.
7. Open http://SERVER_IP:5173. Use the one-click stop CMD file to stop the application.
8. Competition API: POST http://SERVER_IP:5173/v1/chat/completions; check GET /v1/evaluation/health before submitting.

This package excludes .env files, the SQLite database, virtual environments, node_modules, runtime logs, and API keys.
"@
Set-Content -LiteralPath (Join-Path $stageRoot "DEPLOY.txt") -Value $instructions -Encoding UTF8

if (-not $NoZip) {
    $zipPath = Join-Path $OutputDirectory "$packageName.zip"
    Compress-Archive -LiteralPath $stageRoot -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Host "Portable ZIP: $zipPath" -ForegroundColor Green
}
Write-Host "Portable folder: $stageRoot" -ForegroundColor Green
