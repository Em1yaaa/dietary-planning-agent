param(
    [switch]$ForcePythonInstall,
    [switch]$ForceFrontendBuild
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$runtimeDirectory = Join-Path $projectRoot ".runtime"
$venvDirectory = Join-Path $projectRoot ".venv"
$pythonExecutable = Join-Path $venvDirectory "Scripts\python.exe"
$venvLocationMarker = Join-Path $venvDirectory ".fotile-location"
$venvConfiguration = Join-Path $venvDirectory "pyvenv.cfg"
$dependencyState = Join-Path $runtimeDirectory "dependency-fingerprint.txt"
$frontendState = Join-Path $runtimeDirectory "frontend-fingerprint.txt"
$frontendDirectory = Join-Path $projectRoot "frontend"
$frontendBuild = Join-Path $frontendDirectory "build"

function Get-SystemPythonCommand {
    $pyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pyLauncher) {
        $savedErrorPreference = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $pyVersion = & $pyLauncher.Source -3.11 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and [version]($pyVersion | Select-Object -Last 1) -ge [version]"3.11") {
                return [pscustomobject]@{ FilePath = $pyLauncher.Source; Arguments = @("-3.11") }
            }
        } finally {
            $ErrorActionPreference = $savedErrorPreference
        }
    }

    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $pythonCommand) {
        throw "Python 3.11 or later was not found. Install Python and select 'Add Python to PATH'."
    }
    $versionText = & $pythonCommand.Source -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
    if ($LASTEXITCODE -ne 0 -or [version]$versionText -lt [version]"3.11") {
        throw "Python 3.11 or later is required; detected $versionText."
    }
    return [pscustomobject]@{ FilePath = $pythonCommand.Source; Arguments = @() }
}

function Test-ProjectVirtualEnvironment {
    if (-not (Test-Path -LiteralPath $pythonExecutable)) { return $false }
    try {
        $expectedMarker = "$env:COMPUTERNAME|$([IO.Path]::GetFullPath($venvDirectory))"
        if (Test-Path -LiteralPath $venvLocationMarker) {
            $savedMarker = (Get-Content -Raw -LiteralPath $venvLocationMarker).Trim()
            if (-not [string]::Equals($savedMarker, $expectedMarker, [StringComparison]::OrdinalIgnoreCase)) {
                return $false
            }
        } else {
            if (-not (Test-Path -LiteralPath $venvConfiguration)) { return $false }
            $configurationText = Get-Content -Raw -LiteralPath $venvConfiguration
            if ($configurationText.IndexOf([IO.Path]::GetFullPath($venvDirectory), [StringComparison]::OrdinalIgnoreCase) -lt 0) {
                return $false
            }
        }
        $actualPrefix = (& $pythonExecutable -c "import pathlib,sys; print(pathlib.Path(sys.prefix).resolve())" 2>$null | Select-Object -Last 1)
        if ($LASTEXITCODE -ne 0 -or -not $actualPrefix) { return $false }
        return [string]::Equals(
            [IO.Path]::GetFullPath($actualPrefix).TrimEnd('\'),
            [IO.Path]::GetFullPath($venvDirectory).TrimEnd('\'),
            [StringComparison]::OrdinalIgnoreCase
        )
    } catch {
        return $false
    }
}

function Get-DependencyFingerprint {
    $sourceFiles = @(
        (Join-Path $projectRoot "pyproject.toml"),
        (Join-Path $projectRoot "requirements.txt")
    )
    $parts = foreach ($sourceFile in $sourceFiles) {
        if (Test-Path -LiteralPath $sourceFile) {
            (Get-FileHash -Algorithm SHA256 -LiteralPath $sourceFile).Hash
        }
    }
    return ($parts -join "-")
}

function Get-FrontendFingerprint {
    $sourceFiles = @(
        (Join-Path $frontendDirectory "package.json"),
        (Join-Path $frontendDirectory "pnpm-lock.yaml"),
        (Join-Path $frontendDirectory "tsconfig.json"),
        (Join-Path $frontendDirectory "vite.config.ts"),
        (Join-Path $frontendDirectory "index.html"),
        (Join-Path $frontendDirectory "public\home.html")
    )
    $sourceDirectory = Join-Path $frontendDirectory "src"
    if (Test-Path -LiteralPath $sourceDirectory) {
        $sourceFiles += Get-ChildItem -LiteralPath $sourceDirectory -Recurse -File |
            Where-Object { $_.Extension -in @(".ts", ".tsx", ".css", ".json") } |
            Sort-Object FullName |
            Select-Object -ExpandProperty FullName
    }
    $parts = foreach ($sourceFile in $sourceFiles) {
        if (Test-Path -LiteralPath $sourceFile) {
            (Get-FileHash -Algorithm SHA256 -LiteralPath $sourceFile).Hash
        }
    }
    return ($parts -join "-")
}

function Get-NodePackageRunner {
    # The frontend is locked with pnpm. Running npm install against pnpm's
    # node_modules can fail while resolving its symlinked dependency tree.
    $pnpmCommand = Get-Command pnpm.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pnpmCommand) {
        return [pscustomobject]@{ FilePath = $pnpmCommand.Source; InstallArguments = @("install", "--frozen-lockfile"); BuildArguments = @("run", "build"); Name = "pnpm" }
    }
    $corepackCommand = Get-Command corepack.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($corepackCommand) {
        return [pscustomobject]@{ FilePath = $corepackCommand.Source; InstallArguments = @("pnpm", "install", "--frozen-lockfile"); BuildArguments = @("pnpm", "run", "build"); Name = "Corepack/pnpm" }
    }
    $npxCommand = Get-Command npx.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($npxCommand) {
        return [pscustomobject]@{ FilePath = $npxCommand.Source; InstallArguments = @("--yes", "pnpm@11.19.0", "install", "--frozen-lockfile"); BuildArguments = @("--yes", "pnpm@11.19.0", "run", "build"); Name = "npx/pnpm" }
    }
    return $null
}

Set-Location $projectRoot
New-Item -ItemType Directory -Path $runtimeDirectory -Force | Out-Null

$virtualEnvironmentReady = Test-ProjectVirtualEnvironment
if (-not $virtualEnvironmentReady) {
    $systemPython = Get-SystemPythonCommand
    $normalizedRoot = [IO.Path]::GetFullPath($projectRoot).TrimEnd('\')
    $normalizedVenv = [IO.Path]::GetFullPath($venvDirectory).TrimEnd('\')
    if (-not $normalizedVenv.StartsWith("$normalizedRoot\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to recreate a virtual environment outside the project directory: $normalizedVenv"
    }
    if (Test-Path -LiteralPath $venvDirectory) {
        Write-Host "Removing a copied or invalid Python virtual environment..." -ForegroundColor DarkYellow
        Remove-Item -LiteralPath $venvDirectory -Recurse -Force
    }
    Write-Host "Creating a location-specific Python environment..." -ForegroundColor Cyan
    & $systemPython.FilePath @($systemPython.Arguments) -m venv $venvDirectory
    if ($LASTEXITCODE -ne 0) { throw "The Python virtual environment could not be created." }
    $ForcePythonInstall = $true
}

$fingerprint = Get-DependencyFingerprint
$savedFingerprint = if (Test-Path -LiteralPath $dependencyState) {
    (Get-Content -Raw -LiteralPath $dependencyState).Trim()
} else { "" }
$importsReady = $false
if (-not $ForcePythonInstall) {
    $savedErrorPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $pythonExecutable -c "import dateutil,fastapi,httpx,neo4j,numpy,openai,pandas,pydantic,pymupdf,pypdf,sqlalchemy,uvicorn,yaml; from ortools.sat.python import cp_model" 2>$null
        $importsReady = $LASTEXITCODE -eq 0
    } finally {
        $ErrorActionPreference = $savedErrorPreference
    }
}

if ($ForcePythonInstall -or -not $importsReady -or $fingerprint -ne $savedFingerprint) {
    Write-Host "Installing or updating backend dependencies..." -ForegroundColor Cyan
    & $pythonExecutable -m pip install --disable-pip-version-check --upgrade pip setuptools wheel
    if ($LASTEXITCODE -ne 0) { throw "Python package tools could not be updated." }
    $requirementsFile = Join-Path $projectRoot "requirements.txt"
    if (-not (Test-Path -LiteralPath $requirementsFile)) {
        throw "Backend dependency file is missing: $requirementsFile"
    }
    & $pythonExecutable -m pip install --disable-pip-version-check -r $requirementsFile
    if ($LASTEXITCODE -ne 0) { throw "Backend requirements installation failed." }
    & $pythonExecutable -m pip install --disable-pip-version-check --no-deps -e $projectRoot
    if ($LASTEXITCODE -ne 0) { throw "Project editable installation failed." }
    Set-Content -LiteralPath $dependencyState -Value $fingerprint -Encoding UTF8
} else {
    Write-Host "Backend dependencies are ready." -ForegroundColor DarkGreen
}
Set-Content -LiteralPath $venvLocationMarker -Value "$env:COMPUTERNAME|$([IO.Path]::GetFullPath($venvDirectory))" -Encoding UTF8

$frontendReady =
    (Test-Path -LiteralPath (Join-Path $frontendBuild "index.html")) -and
    (Test-Path -LiteralPath (Join-Path $frontendBuild "home.html")) -and
    ((Get-ChildItem -LiteralPath (Join-Path $frontendBuild "assets") -File -ErrorAction SilentlyContinue | Measure-Object).Count -gt 0)
$frontendFingerprint = Get-FrontendFingerprint
$savedFrontendFingerprint = if (Test-Path -LiteralPath $frontendState) {
    (Get-Content -Raw -LiteralPath $frontendState).Trim()
} else { "" }
if (-not $savedFrontendFingerprint -and $frontendReady) {
    $trackedFrontendFiles = @(
        (Join-Path $frontendDirectory "package.json"),
        (Join-Path $frontendDirectory "pnpm-lock.yaml"),
        (Join-Path $frontendDirectory "tsconfig.json"),
        (Join-Path $frontendDirectory "vite.config.ts"),
        (Join-Path $frontendDirectory "index.html"),
        (Join-Path $frontendDirectory "public\home.html")
    )
    $trackedFrontendFiles += Get-ChildItem -LiteralPath (Join-Path $frontendDirectory "src") -Recurse -File |
        Where-Object { $_.Extension -in @(".ts", ".tsx", ".css", ".json") } |
        Select-Object -ExpandProperty FullName
    $latestSourceWrite = $trackedFrontendFiles |
        Where-Object { Test-Path -LiteralPath $_ } |
        ForEach-Object { (Get-Item -LiteralPath $_).LastWriteTimeUtc } |
        Sort-Object -Descending |
        Select-Object -First 1
    $buildWrite = (Get-Item -LiteralPath (Join-Path $frontendBuild "index.html")).LastWriteTimeUtc
    if ($latestSourceWrite -and $buildWrite -ge $latestSourceWrite) {
        $savedFrontendFingerprint = $frontendFingerprint
        Set-Content -LiteralPath $frontendState -Value $frontendFingerprint -Encoding UTF8
    }
}

if ($ForceFrontendBuild -or -not $frontendReady -or $frontendFingerprint -ne $savedFrontendFingerprint) {
    $runner = Get-NodePackageRunner
    if (-not $runner) {
        throw "The frontend production build is missing. Install Node.js 20+ with Corepack (or pnpm) and run the launcher again."
    }
    Write-Host "Building the frontend production files with $($runner.Name)..." -ForegroundColor Cyan
    Push-Location $frontendDirectory
    try {
        & $runner.FilePath @($runner.InstallArguments)
        if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
        & $runner.FilePath @($runner.BuildArguments)
        if ($LASTEXITCODE -ne 0) { throw "Frontend production build failed." }
    } finally {
        Pop-Location
    }
    Set-Content -LiteralPath $frontendState -Value $frontendFingerprint -Encoding UTF8
} else {
    Write-Host "Frontend production files are ready." -ForegroundColor DarkGreen
}

Write-Host "Portable runtime check completed." -ForegroundColor Green
