# Compatibility shim kept for scripts\one_click_deploy.ps1 and scripts\switch_model.py.
# The real implementation now lives in scripts\launcher.ps1 (action: start).
param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$Neo4jHome = "",
    [int]$Neo4jTimeoutSeconds = 90,
    [switch]$NoBrowser,
    [string]$ReloadModel = "",
    [string]$ModelPlatform = ""
)

& (Join-Path $PSScriptRoot "launcher.ps1") -Action start `
    -BackendPort $BackendPort `
    -FrontendPort $FrontendPort `
    -Neo4jHome $Neo4jHome `
    -TimeoutSeconds $Neo4jTimeoutSeconds `
    -NoBrowser:$NoBrowser `
    -ReloadModel $ReloadModel `
    -ModelPlatform $ModelPlatform
exit $LASTEXITCODE
