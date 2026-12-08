<#
  方太膳食智研 · 一键启停统一入口（Windows PowerShell 5.1）

  用法（三个双击入口都指向本脚本）：
    scripts\launcher.ps1                 启动全部服务（默认动作 start）
    scripts\launcher.ps1 status          查看运行状态
    scripts\launcher.ps1 restart         重启全部服务
    scripts\launcher.ps1 stop            停止全部服务

  设计要点：
    1. 中文路径安全：路径不跨控制台管道比较，配置一律按 UTF-8 读取。
    2. 重复执行安全：已就绪的服务直接复用，不抢端口、不重复起进程。
    3. 失败可诊断：启动失败会直接打印对应日志的最后若干行。
    4. 停止可靠：状态文件丢失也能按端口 + 命令行特征认出本项目的进程。
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status")]
    [string]$Action = "start",
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$Neo4jHome = "",
    [int]$TimeoutSeconds = 90,
    [switch]$NoBrowser,
    [switch]$KeepNeo4j,
    [string]$ReloadModel = "",
    [string]$ModelPlatform = ""
)

$ErrorActionPreference = "Stop"

# ---------------------------------------------------------------------------
# 路径与常量
# ---------------------------------------------------------------------------

$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$runtimeDir = Join-Path $projectRoot ".runtime"
$logDir = Join-Path $runtimeDir "logs"
$stateFile = Join-Path $runtimeDir "services.json"
$pythonExe = Join-Path $projectRoot ".venv\Scripts\python.exe"
$frontendBuild = Join-Path $projectRoot "frontend\build"
$bootstrapScript = Join-Path $PSScriptRoot "bootstrap.ps1"
$backendScript = Join-Path $PSScriptRoot "start.ps1"
$frontendScript = Join-Path $PSScriptRoot "start_frontend.ps1"
$neo4jConsoleScript = Join-Path $PSScriptRoot "start_neo4j_console.ps1"
$apiRelease = "competition-2026-10-08"

# ---------------------------------------------------------------------------
# 控制台输出
# ---------------------------------------------------------------------------

function Write-Title {
    param([string]$Text)
    Write-Host ""
    Write-Host "  $Text" -ForegroundColor White -BackgroundColor DarkGreen
    Write-Host ""
}

function Write-Step  { param([string]$Text) Write-Host "  $Text" -ForegroundColor Cyan }
function Write-Ok    { param([string]$Text) Write-Host "    [OK] $Text" -ForegroundColor Green }
function Write-Note  { param([string]$Text) Write-Host "    $Text" -ForegroundColor DarkGray }
function Write-Warn  { param([string]$Text) Write-Host "    [!] $Text" -ForegroundColor Yellow }
function Write-Fail  { param([string]$Text) Write-Host "    [X] $Text" -ForegroundColor Red }

# ---------------------------------------------------------------------------
# 端口 / HTTP 探测
# ---------------------------------------------------------------------------

function Get-ListenerProcessId {
    param([int]$PortNumber)

    $connection = Get-NetTCPConnection -LocalPort $PortNumber -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($connection -and $connection.OwningProcess) { return [int]$connection.OwningProcess }

    $line = netstat -ano -p tcp |
        Select-String -Pattern (":$PortNumber\s+\S+\s+LISTENING\s+(\d+)\s*$") |
        Select-Object -First 1
    if ($line) { return [int]$line.Matches[0].Groups[1].Value }
    return $null
}

function Test-TcpPort {
    param(
        [string]$ComputerName,
        [int]$PortNumber,
        [int]$TimeoutMilliseconds = 800
    )

    # localhost 可能先解析到 IPv6，而服务只监听 IPv4，两个都试一次。
    $targets = @($ComputerName)
    if ($ComputerName -eq "localhost") { $targets = @("127.0.0.1", "::1") }

    foreach ($target in $targets) {
        $client = New-Object System.Net.Sockets.TcpClient
        try {
            $async = $client.BeginConnect($target, $PortNumber, $null, $null)
            if ($async.AsyncWaitHandle.WaitOne($TimeoutMilliseconds, $false)) {
                $client.EndConnect($async)
                return $true
            }
        } catch {
        } finally {
            $client.Close()
        }
    }
    return $false
}

function Get-BackendHealth {
    try { return Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/health" -TimeoutSec 3 } catch { return $null }
}

function Test-BackendReady {
    $health = Get-BackendHealth
    if (-not $health) { return $false }
    return ($health.status -eq "ok" -and $health.feature_family_health -eq $true -and $health.api_release -eq $apiRelease)
}

function Test-FrontendReady {
    try {
        $page = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$FrontendPort/home.html" -TimeoutSec 3
        if ($page.StatusCode -ne 200 -or -not $page.Content.Contains("fotile-enter-app")) { return $false }
        # 前端同时代理 /v1/*，代理通了才说明后端也接上了。
        $probe = Invoke-RestMethod -Uri "http://127.0.0.1:$FrontendPort/v1/evaluation/health" -TimeoutSec 3
        return ($probe.api_release -eq $apiRelease)
    } catch {
        return $false
    }
}

function Wait-PortFree {
    param([int]$PortNumber, [int]$TimeoutSeconds = 15)

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (-not (Get-ListenerProcessId -PortNumber $PortNumber)) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return (-not (Get-ListenerProcessId -PortNumber $PortNumber))
}

# ---------------------------------------------------------------------------
# 进程识别
# ---------------------------------------------------------------------------

function Get-ProcessInfo {
    param([int]$ProcessId)
    return Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
}

function Test-CommandLineMatch {
    param([int]$ProcessId, [string]$Pattern)

    $info = Get-ProcessInfo -ProcessId $ProcessId
    if (-not $info) { return $false }
    $commandLine = [string]$info.CommandLine
    if ([string]::IsNullOrWhiteSpace($commandLine)) { return $false }
    return ($commandLine -match $Pattern)
}

function Show-LogTail {
    param([string]$Path, [int]$Lines = 12)

    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path)) { return }
    Write-Host "    ---- $(Split-Path -Leaf $Path) 最后 $Lines 行 ----" -ForegroundColor DarkGray
    Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction SilentlyContinue |
        ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
}

# ---------------------------------------------------------------------------
# 运行状态文件
# ---------------------------------------------------------------------------

function Read-State {
    if (-not (Test-Path -LiteralPath $stateFile)) { return $null }
    try {
        $state = Get-Content -Raw -Encoding UTF8 -LiteralPath $stateFile | ConvertFrom-Json
    } catch {
        Write-Warn "运行状态文件无法解析，将按端口和命令行特征识别进程。"
        return $null
    }
    if ($state.projectRoot -and
        -not [string]::Equals([string]$state.projectRoot, $projectRoot, [StringComparison]::OrdinalIgnoreCase)) {
        Write-Warn "状态文件来自另一个项目副本，本次忽略。"
        return $null
    }
    return $state
}

# ---------------------------------------------------------------------------
# 配置读取与 Neo4j 定位
# ---------------------------------------------------------------------------

function Get-EnvValue {
    param([string]$Name)

    foreach ($fileName in @(".env.local", ".env")) {
        $envFile = Join-Path $projectRoot $fileName
        if (-not (Test-Path -LiteralPath $envFile)) { continue }
        $escapedName = [regex]::Escape($Name)
        $line = Get-Content -Encoding UTF8 -LiteralPath $envFile |
            Where-Object { $_ -match "^\s*$escapedName\s*=" } |
            Select-Object -Last 1
        if ($line) { return (($line -split "=", 2)[1]).Trim().Trim('"').Trim("'") }
    }
    return $null
}

function Get-Neo4jEndpoint {
    $uri = Get-EnvValue -Name "NEO4J_URI"
    if ([string]::IsNullOrWhiteSpace($uri)) { $uri = "bolt://localhost:7687" }
    try {
        $parsed = [Uri]$uri
    } catch {
        throw "NEO4J_URI 配置无效：$uri"
    }
    $port = if ($parsed.Port -gt 0) { $parsed.Port } else { 7687 }
    $localHosts = @("localhost", "127.0.0.1", "::1", "[::1]")
    return [pscustomobject]@{
        Uri     = $uri
        Host    = $parsed.Host
        Port    = $port
        IsLocal = $localHosts -contains $parsed.Host.ToLowerInvariant()
    }
}

function Resolve-ProjectPath {
    param([string]$Candidate)

    if ([string]::IsNullOrWhiteSpace($Candidate)) { return $null }
    $trimmed = $Candidate.Trim().Trim('"').Trim("'")
    if ([string]::IsNullOrWhiteSpace($trimmed)) { return $null }

    # 项目搬动过以后，配置里可能还是旧位置的 .runtime\tools 绝对路径，映射回当前项目。
    $candidates = @()
    if ([System.IO.Path]::IsPathRooted($trimmed)) {
        $candidates += $trimmed
        if ($trimmed -match '[\\/]\.runtime[\\/]tools[\\/](.+)$') {
            $candidates += (Join-Path $runtimeDir ("tools\" + $Matches[1]))
        }
    } else {
        $candidates += (Join-Path $projectRoot $trimmed)
    }

    foreach ($path in $candidates) {
        if (Test-Path -LiteralPath $path) { return (Resolve-Path -LiteralPath $path).Path }
    }
    return $null
}

function Get-BundledToolDirectory {
    param([string]$Pattern)

    $toolsDir = Join-Path $runtimeDir "tools"
    if (-not (Test-Path -LiteralPath $toolsDir)) { return @() }
    return @(Get-ChildItem -LiteralPath $toolsDir -Directory -Filter $Pattern -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        Select-Object -ExpandProperty FullName)
}

function Get-JavaHomePath {
    $configured = Resolve-ProjectPath -Candidate (Get-EnvValue -Name "JAVA_HOME")
    if ($configured) { return $configured }
    foreach ($jdk in (Get-BundledToolDirectory -Pattern "jdk*")) {
        if (Test-Path -LiteralPath (Join-Path $jdk "bin\java.exe")) { return $jdk }
    }
    return (Resolve-ProjectPath -Candidate $env:JAVA_HOME)
}

function Get-Neo4jCommandPath {
    $homes = @()
    foreach ($raw in @($Neo4jHome, (Get-EnvValue -Name "NEO4J_HOME"), $env:NEO4J_HOME)) {
        $resolved = Resolve-ProjectPath -Candidate $raw
        if ($resolved) { $homes += $resolved }
    }
    $homes += Get-BundledToolDirectory -Pattern "neo4j*"

    foreach ($homeDir in ($homes | Select-Object -Unique)) {
        foreach ($leaf in @("neo4j.ps1", "neo4j.bat")) {
            $candidate = Join-Path $homeDir "bin\$leaf"
            if (Test-Path -LiteralPath $candidate) { return $candidate }
        }
    }

    $command = Get-Command neo4j -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command -and $command.Path) { return $command.Path }
    return $null
}

# ---------------------------------------------------------------------------
# 启动子进程
# ---------------------------------------------------------------------------

function Start-DetachedProcess {
    param(
        [string]$ScriptPath,
        [string[]]$Arguments = @(),
        [string]$LogName = "service"
    )

    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $logPath = Join-Path $logDir "$LogName-$stamp.log"
    $powershellExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"

    # 由 cmd 做输出重定向，而不是让子 PowerShell 用 *> 收集：
    # 后者会把长跑服务的输出屯在 PowerShell 管道里，日志迟迟不落盘甚至丢行。
    $serviceCommand = "`"$powershellExe`" -NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$ScriptPath`""
    if ($Arguments.Count -gt 0) { $serviceCommand = "$serviceCommand $($Arguments -join ' ')" }

    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = Join-Path $env:SystemRoot "System32\cmd.exe"
    $startInfo.Arguments = "/c ""$serviceCommand > ""$logPath"" 2>&1"""
    $startInfo.WorkingDirectory = $projectRoot
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true

    # 用 ProcessStartInfo 而不是 Start-Process：后者在环境变量存在仅大小写不同的
    # 重复项（HTTPS_PROXY / https_proxy）时会抛“已添加相同键”，而这里让子进程
    # 直接继承环境块，不经过字典复制。
    $process = [System.Diagnostics.Process]::Start($startInfo)
    return [pscustomobject]@{ Process = $process; LogPath = $logPath }
}

# ---------------------------------------------------------------------------
# Neo4j 启停
# ---------------------------------------------------------------------------

function Start-Neo4jInstance {
    param($Endpoint)

    $record = [ordered]@{
        uri = $Endpoint.Uri; host = $Endpoint.Host; port = $Endpoint.Port
        mode = "external"; serviceName = $null; commandPath = $null
        consoleLauncherProcessId = $null; processId = $null; owned = $false
    }

    if (Test-TcpPort -ComputerName $Endpoint.Host -PortNumber $Endpoint.Port) {
        Write-Ok "Neo4j 已在运行（$($Endpoint.Host):$($Endpoint.Port)），直接复用。"
        if ($Endpoint.IsLocal) {
            $listenerPid = Get-ListenerProcessId -PortNumber $Endpoint.Port
            $record.processId = $listenerPid
            $info = Get-ProcessInfo -ProcessId $listenerPid
            $imagePath = if ($info -and $info.ExecutablePath) { [string]$info.ExecutablePath } else { "" }
            $toolsDir = Join-Path $runtimeDir "tools"
            if ($imagePath -and $imagePath.IndexOf($toolsDir, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
                # 本项目自带发行版跑起来的实例，认领为自有，停止命令能直接关掉。
                $record.mode = "console"
                $record.owned = $true
            }
        }
        return [pscustomobject]$record
    }

    $service = Get-Service -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match "neo4j" -or $_.DisplayName -match "neo4j" } |
        Sort-Object @{ Expression = { if ($_.Status -eq "Running") { 0 } else { 1 } } }, Name |
        Select-Object -First 1

    if ($service) {
        Write-Step "启动 Neo4j Windows 服务：$($service.Name)"
        try {
            Start-Service -Name $service.Name -ErrorAction Stop
        } catch {
            throw "Neo4j 服务启动失败，请右键以管理员身份运行启动脚本：$($_.Exception.Message)"
        }
        $record.mode = "service"
        $record.serviceName = $service.Name
        $record.owned = $true
    } else {
        $commandPath = Get-Neo4jCommandPath
        if (-not $commandPath) {
            throw "找不到 Neo4j：没有运行中的实例、没有 Windows 服务，也没有配置 NEO4J_HOME 或自带发行版。"
        }

        $neo4jHomeDir = Split-Path -Parent (Split-Path -Parent $commandPath)
        if ($neo4jHomeDir -and (Test-Path -LiteralPath $neo4jHomeDir)) { $env:NEO4J_HOME = $neo4jHomeDir }

        $javaHome = Get-JavaHomePath
        if ($javaHome) {
            $env:JAVA_HOME = $javaHome
            $javaBin = Join-Path $javaHome "bin"
            if ((Test-Path -LiteralPath $javaBin) -and ($env:PATH -notlike "$javaBin;*")) {
                $env:PATH = "$javaBin;$env:PATH"
            }
        }

        # 全新数据目录时，用 .env 里的口令初始化，避免首次连接要求改密。
        $password = Get-EnvValue -Name "NEO4J_PASSWORD"
        if ($neo4jHomeDir -and $password) {
            $systemDb = Join-Path $neo4jHomeDir "data\databases\system"
            if (-not (Test-Path -LiteralPath $systemDb)) {
                $adminTool = @("neo4j-admin.ps1", "neo4j-admin.bat") |
                    ForEach-Object { Join-Path $neo4jHomeDir "bin\$_" } |
                    Where-Object { Test-Path -LiteralPath $_ } |
                    Select-Object -First 1
                if ($adminTool) {
                    Write-Step "按 .env 初始化 Neo4j 初始密码"
                    $savedPreference = $ErrorActionPreference
                    $ErrorActionPreference = "Continue"
                    try { & $adminTool dbms set-initial-password $password 2>&1 | Out-Null } finally {
                        $ErrorActionPreference = $savedPreference
                    }
                }
            }
        }

        Write-Step "以后台控制台方式启动 Neo4j"
        $launcher = Start-DetachedProcess -ScriptPath $neo4jConsoleScript `
            -Arguments @("-CommandPath", "`"$commandPath`"") -LogName "neo4j"
        $record.mode = "console"
        $record.commandPath = $commandPath
        $record.consoleLauncherProcessId = $launcher.Process.Id
        $record.owned = $true
    }

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-TcpPort -ComputerName $Endpoint.Host -PortNumber $Endpoint.Port) { break }
        Start-Sleep -Milliseconds 500
    }
    if (-not (Test-TcpPort -ComputerName $Endpoint.Host -PortNumber $Endpoint.Port)) {
        throw "Neo4j 在 $TimeoutSeconds 秒内没有就绪（$($Endpoint.Host):$($Endpoint.Port)）。"
    }

    if ($Endpoint.IsLocal) { $record.processId = Get-ListenerProcessId -PortNumber $Endpoint.Port }
    Write-Ok "Neo4j 就绪。"
    return [pscustomobject]$record
}

function Stop-Neo4jInstance {
    param($Neo4jState, [int]$DefaultPort)

    $port = if ($Neo4jState -and $Neo4jState.port) { [int]$Neo4jState.port } else { $DefaultPort }
    $host_ = if ($Neo4jState -and $Neo4jState.host) { [string]$Neo4jState.host } else { "localhost" }
    $listenerPid = Get-ListenerProcessId -PortNumber $port

    if (-not $listenerPid) {
        Write-Ok "Neo4j 未在运行（端口 $port 空闲）。"
        return
    }

    $mode = if ($Neo4jState) { [string]$Neo4jState.mode } else { "" }
    $owned = if ($Neo4jState) { [bool]$Neo4jState.owned } else { $false }

    # 没有状态记录时：只认本项目 .runtime\tools 下的实例，别动用户自己装的库。
    if (-not $Neo4jState) {
        $info = Get-ProcessInfo -ProcessId $listenerPid
        $imagePath = if ($info -and $info.ExecutablePath) { [string]$info.ExecutablePath } else { "" }
        $toolsDir = Join-Path $runtimeDir "tools"
        if (-not $imagePath -or $imagePath.IndexOf($toolsDir, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
            Write-Warn "端口 $port 上的 Neo4j 不是本项目启动的，已跳过。"
            return
        }
        $owned = $true
        $mode = "console"
    }

    if (-not $owned) {
        Write-Ok "Neo4j 不是本脚本启动的，保持运行。"
        return
    }

    Write-Step "停止 Neo4j（端口 $port）"
    if ($mode -eq "service" -and $Neo4jState.serviceName) {
        try {
            Stop-Service -Name ([string]$Neo4jState.serviceName) -ErrorAction Stop
        } catch {
            throw "Neo4j 服务停止失败，请以管理员身份运行停止脚本：$($_.Exception.Message)"
        }
    } elseif ($mode -eq "command" -and $Neo4jState.commandPath) {
        $commandPath = [string]$Neo4jState.commandPath
        if (Test-Path -LiteralPath $commandPath) {
            & $commandPath stop | Out-Null
        }
    } else {
        # 控制台模式：先按启动器进程树整棵结束，再兜底结束数据库进程本身。
        $launcherPid = if ($Neo4jState -and $Neo4jState.consoleLauncherProcessId) { [int]$Neo4jState.consoleLauncherProcessId } else { 0 }
        if ($launcherPid -and (Get-Process -Id $launcherPid -ErrorAction SilentlyContinue)) {
            & taskkill.exe /PID $launcherPid /T /F 2>&1 | Out-Null
            Start-Sleep -Milliseconds 800
        }
        if (Get-Process -Id $listenerPid -ErrorAction SilentlyContinue) {
            & taskkill.exe /PID $listenerPid /T /F 2>&1 | Out-Null
        }
    }

    if (-not (Wait-PortFree -PortNumber $port -TimeoutSeconds 45)) {
        throw "Neo4j 未在 45 秒内停止（端口 $port 仍被占用）。"
    }
    Write-Ok "Neo4j 已停止。"
}

# ---------------------------------------------------------------------------
# 后端 / 前端启停
# ---------------------------------------------------------------------------

function Stop-ProjectProcess {
    param(
        [string]$DisplayName,
        [int]$PortNumber,
        [string]$Pattern,
        $RecordedProcessId
    )

    $listenerPid = Get-ListenerProcessId -PortNumber $PortNumber
    if (-not $listenerPid) {
        Write-Ok "$DisplayName 未在运行（端口 $PortNumber 空闲）。"
        return
    }

    $identified = $false
    if ($RecordedProcessId -and ([int]$RecordedProcessId -eq $listenerPid)) {
        $identified = $true
    } elseif (Test-CommandLineMatch -ProcessId $listenerPid -Pattern $Pattern) {
        $identified = $true
    }

    if (-not $identified) {
        Write-Warn "端口 $PortNumber 被进程 $listenerPid 占用，但不是本项目的 $DisplayName，已跳过。"
        return
    }

    Write-Step "停止$DisplayName（PID $listenerPid，端口 $PortNumber）"
    Stop-Process -Id $listenerPid -Force -ErrorAction SilentlyContinue
    if (-not (Wait-PortFree -PortNumber $PortNumber -TimeoutSeconds 12)) {
        & taskkill.exe /PID $listenerPid /T /F 2>&1 | Out-Null
        if (-not (Wait-PortFree -PortNumber $PortNumber -TimeoutSeconds 8)) {
            throw "$DisplayName 没有停止，端口 $PortNumber 仍被占用。"
        }
    }
    Write-Ok "$DisplayName 已停止。"
}

# ---------------------------------------------------------------------------
# 各动作
# ---------------------------------------------------------------------------

function Invoke-Start {
    Write-Title "方太膳食智研 · 一键启动"
    Write-Note "项目目录：$projectRoot"

    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $state = Read-State

    Write-Step "[1/5] 检查运行环境"
    & $bootstrapScript
    if (-not (Test-Path -LiteralPath $pythonExe)) { throw "Python 虚拟环境缺失：$pythonExe" }
    if (-not (Test-Path -LiteralPath (Join-Path $frontendBuild "home.html"))) {
        throw "前端构建产物缺失：$frontendBuild"
    }

    $endpoint = Get-Neo4jEndpoint

    Write-Step "[2/5] 准备 Neo4j"
    $neo4jState = Start-Neo4jInstance -Endpoint $endpoint

    Write-Step "[3/5] 准备后端 API"
    $backendListener = Get-ListenerProcessId -PortNumber $BackendPort
    $backendReady = Test-BackendReady
    $backendLauncherPid = $null
    $backendLog = $null

    if ($backendListener -and ($ReloadModel -or -not $backendReady)) {
        $isOurs = ($state -and $state.backendProcessId -and ([int]$state.backendProcessId -eq $backendListener)) -or
            (Test-CommandLineMatch -ProcessId $backendListener -Pattern "uvicorn.*app\.api:app")
        if (-not $isOurs) {
            throw "端口 $BackendPort 被进程 $backendListener 占用，且不是本项目后端。请先运行停止脚本，或关闭该进程。"
        }
        Write-Note "后端需要重启（模型切换或接口版本变化）。"
        Stop-Process -Id $backendListener -Force -ErrorAction SilentlyContinue
        if (-not (Wait-PortFree -PortNumber $BackendPort -TimeoutSeconds 15)) {
            throw "后端进程没有释放端口 $BackendPort。"
        }
        $backendReady = $false
    }

    if ($backendReady) {
        Write-Ok "后端已在运行，直接复用。"
    } else {
        Write-Note "启动 uvicorn（app.api:app）"
        $backendLauncher = Start-DetachedProcess -ScriptPath $backendScript `
            -Arguments @("-Port", "$BackendPort") -LogName "backend"
        $backendLauncherPid = $backendLauncher.Process.Id
        $backendLog = $backendLauncher.LogPath
    }

    Write-Step "[4/5] 准备前端服务"
    $frontendListener = Get-ListenerProcessId -PortNumber $FrontendPort
    $frontendReady = Test-FrontendReady
    $frontendLauncherPid = $null
    $frontendLog = $null

    if ($frontendListener -and -not $frontendReady) {
        $isOurs = ($state -and $state.frontendProcessId -and ([int]$state.frontendProcessId -eq $frontendListener)) -or
            (Test-CommandLineMatch -ProcessId $frontendListener -Pattern "serve_frontend\.py")
        if (-not $isOurs) {
            throw "端口 $FrontendPort 被进程 $frontendListener 占用，且不是本项目前端。请先运行停止脚本，或关闭该进程。"
        }
        Write-Note "前端接口代理异常，重新拉起前端服务。"
        Stop-Process -Id $frontendListener -Force -ErrorAction SilentlyContinue
        if (-not (Wait-PortFree -PortNumber $FrontendPort -TimeoutSeconds 10)) {
            throw "前端进程没有释放端口 $FrontendPort。"
        }
        $frontendReady = $false
    }

    if ($frontendReady) {
        Write-Ok "前端已在运行，直接复用。"
    } else {
        Write-Note "启动静态服务 + /v1 代理"
        $frontendLauncher = Start-DetachedProcess -ScriptPath $frontendScript `
            -Arguments @("-ListenAddress", "0.0.0.0", "-Port", "$FrontendPort", "-BackendPort", "$BackendPort") `
            -LogName "frontend"
        $frontendLauncherPid = $frontendLauncher.Process.Id
        $frontendLog = $frontendLauncher.LogPath
    }

    Write-Step "[5/5] 等待服务就绪"
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $backendReady = $false
    $frontendReady = $false
    while ((Get-Date) -lt $deadline) {
        $backendReady = Test-BackendReady
        $frontendReady = Test-FrontendReady
        if ($backendReady -and $frontendReady) { break }
        Write-Host "." -NoNewline -ForegroundColor DarkGray
        Start-Sleep -Milliseconds 800
    }
    Write-Host ""

    if (-not $backendReady -or -not $frontendReady) {
        if (-not $backendReady) {
            Write-Fail "后端未就绪。"
            Show-LogTail -Path $backendLog
        }
        if (-not $frontendReady) {
            Write-Fail "前端未就绪。"
            Show-LogTail -Path $frontendLog
        }
        throw "服务在 $TimeoutSeconds 秒内没有全部就绪，详见 .runtime\logs。"
    }

    $backendPid = Get-ListenerProcessId -PortNumber $BackendPort
    $frontendPid = Get-ListenerProcessId -PortNumber $FrontendPort
    $stateObject = [ordered]@{
        projectRoot              = $projectRoot
        startedAt                = (Get-Date).ToString("o")
        backendPort              = $BackendPort
        frontendPort             = $FrontendPort
        backendListenAddress     = "0.0.0.0"
        frontendListenAddress    = "0.0.0.0"
        backendProcessId         = $backendPid
        frontendProcessId        = $frontendPid
        backendLauncherProcessId = $backendLauncherPid
        frontendLauncherProcessId = $frontendLauncherPid
        neo4j                    = $neo4jState
    }
    $stateObject | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $stateFile -Encoding UTF8

    if ($ReloadModel) {
        $health = Get-BackendHealth
        if (-not $health -or $health.llm_intent_model -ne $ReloadModel -or $health.llm_platform -ne $ModelPlatform) {
            throw "服务已启动，但运行中的后端没有加载模型 $ModelPlatform / $ReloadModel，请检查 .env.local。"
        }
        Write-Ok "当前文本模型：$ModelPlatform / $ReloadModel"
    }

    Write-Host ""
    Write-Host "  ── 已启动 ──────────────────────────────────────" -ForegroundColor Green
    Write-Host "   首页      http://127.0.0.1:$FrontendPort/" -ForegroundColor White
    Write-Host "   API 文档  http://127.0.0.1:$BackendPort/docs" -ForegroundColor White
    Write-Host "   Neo4j     $($endpoint.Uri)" -ForegroundColor White

    $lanAddresses = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -ne "127.0.0.1" -and $_.IPAddress -notlike "169.254.*" } |
        Select-Object -ExpandProperty IPAddress -Unique
    foreach ($address in $lanAddresses) {
        Write-Host "   局域网    http://$($address):$FrontendPort/" -ForegroundColor DarkGray
    }
    Write-Host "  ────────────────────────────────────────────────" -ForegroundColor Green
    Write-Host "   停止：双击 一键停止.cmd    日志：.runtime\logs" -ForegroundColor DarkGray
    Write-Host ""

    if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$FrontendPort/" }
}

function Invoke-Stop {
    Write-Title "方太膳食智研 · 一键停止"

    $state = Read-State
    if ($state) {
        if ($state.backendPort) { $BackendPort = [int]$state.backendPort }
        if ($state.frontendPort) { $FrontendPort = [int]$state.frontendPort }
    }

    Stop-ProjectProcess -DisplayName "后端 API" -PortNumber $BackendPort `
        -Pattern "uvicorn.*app\.api:app" -RecordedProcessId $(if ($state) { $state.backendProcessId } else { $null })
    Stop-ProjectProcess -DisplayName "前端服务" -PortNumber $FrontendPort `
        -Pattern "serve_frontend\.py" -RecordedProcessId $(if ($state) { $state.frontendProcessId } else { $null })

    if ($KeepNeo4j) {
        Write-Ok "按参数要求保留 Neo4j 运行。"
    } else {
        $neo4jState = if ($state) { $state.neo4j } else { $null }
        Stop-Neo4jInstance -Neo4jState $neo4jState -DefaultPort 7687
    }

    if (Test-Path -LiteralPath $stateFile) { Remove-Item -LiteralPath $stateFile -Force }
    Write-Host ""
    Write-Host "  全部服务已停止。" -ForegroundColor Green
    Write-Host ""
}

function Show-Status {
    Write-Title "方太膳食智研 · 运行状态"

    $state = Read-State
    if ($state) {
        if ($state.backendPort) { $BackendPort = [int]$state.backendPort }
        if ($state.frontendPort) { $FrontendPort = [int]$state.frontendPort }
    }
    $endpoint = Get-Neo4jEndpoint

    Write-Host ("  {0,-8} {1,-7} {2,-8} {3}" -f "服务", "端口", "PID", "状态") -ForegroundColor DarkGray
    Write-Host ("  {0,-8} {1,-7} {2,-8} {3}" -f "----", "----", "----", "----") -ForegroundColor DarkGray

    $rows = @(
        @{ Name = "Neo4j"; Port = $endpoint.Port; Ready = (Test-TcpPort -ComputerName $endpoint.Host -PortNumber $endpoint.Port) },
        @{ Name = "后端"; Port = $BackendPort; Ready = (Test-BackendReady) },
        @{ Name = "前端"; Port = $FrontendPort; Ready = (Test-FrontendReady) }
    )

    foreach ($row in $rows) {
        $pid_ = Get-ListenerProcessId -PortNumber $row.Port
        $stateText = if ($row.Ready) { "运行中" } else { "未运行" }
        $color = if ($row.Ready) { "Green" } else { "DarkGray" }
        $pidText = if ($pid_) { "$pid_" } else { "-" }
        Write-Host ("  {0,-8} {1,-7} {2,-8} {3}" -f $row.Name, $row.Port, $pidText, $stateText) -ForegroundColor $color
    }

    if ($state -and $state.startedAt) {
        Write-Host ""
        Write-Note "本次启动：$($state.startedAt)"
    }
    if (Test-BackendReady) {
        $health = Get-BackendHealth
        Write-Note "菜谱 $($health.recipes) 道 / 用户 $($health.users) 个 / 模型 $($health.llm_platform) $($health.llm_intent_model)"
        Write-Host "  首页 http://127.0.0.1:$FrontendPort/" -ForegroundColor White
    }
    Write-Host ""
}

try {
    switch ($Action) {
        "start"   { Invoke-Start }
        "stop"    { Invoke-Stop }
        "restart" {
            Invoke-Stop
            Start-Sleep -Milliseconds 800
            Invoke-Start
        }
        "status"  { Show-Status }
    }
    exit 0
} catch {
    Write-Host ""
    Write-Fail $_.Exception.Message
    Write-Host "    更多线索：$logDir" -ForegroundColor DarkGray
    Write-Host ""
    exit 1
}
