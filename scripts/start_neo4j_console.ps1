param(
    [Parameter(Mandatory = $true)]
    [string]$CommandPath
)

$ErrorActionPreference = "Stop"
& $CommandPath console
exit $LASTEXITCODE

