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
        # Read as UTF-8: pyvenv.cfg and the location marker contain the project path,
        # which may include non-ASCII characters (for example a Chinese directory name).
        # Windows PowerShell 5.1 would otherwise decode them with the ANSI code page and
        # wrongly decide that the environment has to be rebuilt from scratch.
        $expectedMarker = "$env:COMPUTERNAME|$([IO.Path]::GetFullPath($venvDirectory))"
        if (Test-Path -LiteralPath $venvLocationMarker) {
            $savedMarker = (Get-Content -Raw -Encoding UTF8 -LiteralPath $venvLocationMarker).Trim()
            if (-not [string]::Equals($savedMarker, $expectedMarker, [StringComparison]::OrdinalIgnoreCase)) {
                return $false
            }
        } else {
            if (-not (Test-Path -LiteralPath $venvConfiguration)) { return $false }
            $configurationText = Get-Content -Raw -Encoding UTF8 -LiteralPath $venvConfiguration
            if ($configurationText.IndexOf([IO.Path]::GetFullPath($venvDirectory), [StringComparison]::OrdinalIgnoreCase) -lt 0) {
                return $false
            }
        }
        # Compare inside Python and use the exit code: piping a path through the console
        # would be decoded with the console code page and break on non-ASCII paths
        # (or whenever PYTHONUTF8/PYTHONIOENCODING changes Python's output encoding).
        $savedPrefixPreference = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & $pythonExecutable -c "import os,sys; actual=os.path.normcase(os.path.realpath(sys.prefix)); expected=os.path.normcase(os.path.realpath(sys.argv[1])); sys.exit(0 if actual==expected else 1)" $venvDirectory 2>$null
            return ($LASTEXITCODE -eq 0)
        } finally {
            $ErrorActionPreference = $savedPrefixPreference
        }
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

function Get-FrontendSourceFiles {
    $sourceFiles = @(
        (Join-Path $projectRoot "app\product\recipe_images.json"),
        (Join-Path $frontendDirectory "package.json"),
        (Join-Path $frontendDirectory "pnpm-lock.yaml"),
        (Join-Path $frontendDirectory "tsconfig.json"),
        (Join-Path $frontendDirectory "vite.config.ts"),
        (Join-Path $frontendDirectory "index.html"),
        (Join-Path $frontendDirectory "public\home.html"),
        (Join-Path $frontendDirectory "public\favicon.svg")
    )
    $sourceDirectory = Join-Path $frontendDirectory "src"
    if (Test-Path -LiteralPath $sourceDirectory) {
        $sourceFiles += Get-ChildItem -LiteralPath $sourceDirectory -Recurse -File |
            Where-Object { $_.Extension -in @(".ts", ".tsx", ".css", ".json") } |
            Sort-Object FullName |
            Select-Object -ExpandProperty FullName
    }
    return ($sourceFiles + $landingAssets.FullName) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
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

function Invoke-PipInstall {
    param(
        [Parameter(Mandatory = $true)][string[]]$PipArguments,
        [string]$Description = "Python packages"
    )

    # Try the configured index first, then fall back to a domestic mirror. A bare
    # `pip install` reaches pypi.org, which is frequently unreachable or extremely
    # slow from mainland China — that used to abort the whole one-click launcher.
    $attempts = New-Object System.Collections.Generic.List[object]
    $configuredIndex = $env:FOTILE_PIP_INDEX_URL
    if (-not [string]::IsNullOrWhiteSpace($configuredIndex)) {
        $trustedHost = try { ([Uri]$configuredIndex).Host } catch { "" }
        $extra = @("--index-url", $configuredIndex)
        if ($trustedHost) { $extra += @("--trusted-host", $trustedHost) }
        $attempts.Add([pscustomobject]@{ Label = $configuredIndex; Arguments = $extra })
    } else {
        $attempts.Add([pscustomobject]@{ Label = "PyPI"; Arguments = @() })
        $attempts.Add([pscustomobject]@{
            Label = "mirrors.aliyun.com"
            Arguments = @("--index-url", "https://mirrors.aliyun.com/pypi/simple/", "--trusted-host", "mirrors.aliyun.com")
        })
    }

    $savedErrorPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        foreach ($attempt in $attempts) {
            Write-Host "  $Description via $($attempt.Label)" -ForegroundColor DarkCyan
            & $pythonExecutable -m pip install --no-cache-dir --disable-pip-version-check @($attempt.Arguments) @PipArguments
            if ($LASTEXITCODE -eq 0) { return $true }
            Write-Warning "Installing $Description through $($attempt.Label) failed with exit code $LASTEXITCODE."
        }
    } finally {
        $ErrorActionPreference = $savedErrorPreference
    }
    return $false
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
    # Record the location immediately: if the dependency install below is interrupted,
    # the next launch must reuse this environment instead of deleting and rebuilding it.
    Set-Content -LiteralPath $venvLocationMarker -Value "$env:COMPUTERNAME|$([IO.Path]::GetFullPath($venvDirectory))" -Encoding UTF8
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
        & $pythonExecutable -c "import dateutil,fastapi,httpx,neo4j,numpy,openai,pandas,pydantic,pymupdf,pypdf,sqlalchemy,uvicorn,yaml; from ortools.sat.python import cp_model; from langchain_classic.retrievers import EnsembleRetriever" 2>$null
        $importsReady = $LASTEXITCODE -eq 0
    } finally {
        $ErrorActionPreference = $savedErrorPreference
    }
}

if ($ForcePythonInstall -or -not $importsReady -or $fingerprint -ne $savedFingerprint) {
    Write-Host "Installing or updating backend dependencies..." -ForegroundColor Cyan
    if (-not (Invoke-PipInstall -PipArguments @("--upgrade", "pip", "setuptools", "wheel") -Description "package tools")) {
        throw "Python package tools could not be updated."
    }
    $requirementsFile = Join-Path $projectRoot "requirements.txt"
    if (-not (Test-Path -LiteralPath $requirementsFile)) {
        throw "Backend dependency file is missing: $requirementsFile"
    }
    if (-not (Invoke-PipInstall -PipArguments @("-r", $requirementsFile) -Description "backend requirements")) {
        throw "Backend requirements installation failed. Check the network or set FOTILE_PIP_INDEX_URL to a reachable mirror."
    }
    if (-not (Invoke-PipInstall -PipArguments @("--no-deps", "--no-build-isolation", "-e", $projectRoot) -Description "project package")) {
        throw "Project editable installation failed."
    }
    Set-Content -LiteralPath $dependencyState -Value $fingerprint -Encoding UTF8
} else {
    Write-Host "Backend dependencies are ready." -ForegroundColor DarkGreen
}
Set-Content -LiteralPath $venvLocationMarker -Value "$env:COMPUTERNAME|$([IO.Path]::GetFullPath($venvDirectory))" -Encoding UTF8

$landingAssets = @(Get-ChildItem -LiteralPath (Join-Path $frontendDirectory "public\assets\shanbao") -File -ErrorAction SilentlyContinue | Sort-Object Name)
$missingLandingAssets = @($landingAssets | Where-Object {
    -not (Test-Path -LiteralPath (Join-Path $frontendBuild ("assets\shanbao\" + $_.Name)))
})
$frontendReady =
    (Test-Path -LiteralPath (Join-Path $frontendBuild "index.html")) -and
    (Test-Path -LiteralPath (Join-Path $frontendBuild "home.html")) -and
    ($missingLandingAssets.Count -eq 0) -and
    ((Get-ChildItem -LiteralPath (Join-Path $frontendBuild "assets") -File -ErrorAction SilentlyContinue | Measure-Object).Count -gt 0)
$trackedFrontendFiles = @(Get-FrontendSourceFiles)
$frontendFingerprint = ($trackedFrontendFiles | ForEach-Object { (Get-FileHash -Algorithm SHA256 -LiteralPath $_).Hash }) -join "-"
$savedFrontendFingerprint = if (Test-Path -LiteralPath $frontendState) {
    (Get-Content -Raw -LiteralPath $frontendState).Trim()
} else { "" }
if ($frontendReady -and -not $ForceFrontendBuild) {
    # 构建产物比所有被跟踪的源文件都新，就认为它是最新的：
    # 即使指纹文件丢了（或曾在脚本外手动构建过），也不必再白跑一次几分钟的构建。
    # 用 foreach 取最大值：把 ForEach-Object 串到 Select-Object -First 下游时，
    # Windows PowerShell 5.1 会多跑一次空迭代，导致 Get-Item 收到空路径。
    $latestSourceWrite = $null
    foreach ($trackedFile in $trackedFrontendFiles) {
        $writtenAt = (Get-Item -LiteralPath $trackedFile).LastWriteTimeUtc
        if (-not $latestSourceWrite -or $writtenAt -gt $latestSourceWrite) { $latestSourceWrite = $writtenAt }
    }
    $buildWrite = (Get-Item -LiteralPath (Join-Path $frontendBuild "index.html")).LastWriteTimeUtc
    if ($latestSourceWrite -and $buildWrite -ge $latestSourceWrite -and
        $frontendFingerprint -ne $savedFrontendFingerprint) {
        Write-Host "The frontend build is newer than its sources; recording the current fingerprint." -ForegroundColor DarkGreen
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
        # pnpm 会把脚本命令行回显到 stderr，在 ErrorActionPreference=Stop 下会被
        # PowerShell 5.1 当成终止错误，从而误判构建失败。这里按退出码判断。
        $savedBuildPreference = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & $runner.FilePath @($runner.InstallArguments)
            if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
            & $runner.FilePath @($runner.BuildArguments)
            if ($LASTEXITCODE -ne 0) { throw "Frontend production build failed." }
        } finally {
            $ErrorActionPreference = $savedBuildPreference
        }
    } finally {
        Pop-Location
    }
    Set-Content -LiteralPath $frontendState -Value $frontendFingerprint -Encoding UTF8
} else {
    Write-Host "Frontend production files are ready." -ForegroundColor DarkGreen
}

Write-Host "Portable runtime check completed." -ForegroundColor Green
