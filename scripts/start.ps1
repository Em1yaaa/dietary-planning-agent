param([int]$Port = 8000)
$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot
$existingHealth = $null
try { $existingHealth = Invoke-RestMethod "http://localhost:$Port/health" -TimeoutSec 2 } catch { }
if ($existingHealth -and $existingHealth.status -eq "ok" -and
    $existingHealth.feature_family_health -eq $true -and
    $existingHealth.api_release -eq "competition-2026-10-08") {
    Write-Host "Backend is already running; no second process was started." -ForegroundColor Green
    Write-Host "API: http://localhost:$Port"
    Write-Host "Swagger: http://localhost:$Port/docs"
    Write-Host "Loaded recipes: $($existingHealth.recipes); users: $($existingHealth.users)."
    exit 0
}
if ($existingHealth -and $existingHealth.status -eq "ok") {
    throw "An older project backend is still running on port $Port. Stop it before starting the current family-health API."
}
$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($listener) {
    try {
        $process = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
        $processName = if ($process) { $process.ProcessName } else { "unknown" }
        throw "Port $Port is occupied by $processName (PID $($listener.OwningProcess)). Stop it or run scripts/start.ps1 -Port 8001."
    } catch { throw }
}
$netstatMatch = netstat -ano -p tcp | Select-String -Pattern (":$Port\s+.*LISTENING\s+(\d+)\s*$") | Select-Object -First 1
if ($netstatMatch) {
    $occupiedPid = [int]$netstatMatch.Matches[0].Groups[1].Value
    $process = Get-Process -Id $occupiedPid -ErrorAction SilentlyContinue
    $processName = if ($process) { $process.ProcessName } else { "unknown" }
    throw "Port $Port is occupied by $processName (PID $occupiedPid). The backend may already be running. Open http://localhost:$Port/docs or stop that process."
}
& .\.venv\Scripts\python.exe -m uvicorn app.api:app --host 0.0.0.0 --port $Port
