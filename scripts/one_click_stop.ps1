# Compatibility shim kept for scripts\one_click_deploy.ps1.
# The real implementation now lives in scripts\launcher.ps1 (action: stop).
param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [switch]$KeepNeo4j
)

& (Join-Path $PSScriptRoot "launcher.ps1") -Action stop `
    -BackendPort $BackendPort `
    -FrontendPort $FrontendPort `
    -KeepNeo4j:$KeepNeo4j
exit $LASTEXITCODE
