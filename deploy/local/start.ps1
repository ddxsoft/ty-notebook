[CmdletBinding()]
param(
    [int]$ApiPort = 8101,
    [int]$WebPort = 8080,
    [string]$DataDir = "",
    [string]$Python = "",
    [string]$Node = "",
    [switch]$NoBrowser
)

# Local 一键启动入口：无需 Docker、PostgreSQL、Redis、Celery Worker 或 Beat。
$ErrorActionPreference = "Stop"
$deployRoot = $PSScriptRoot
$backendRoot = (Resolve-Path (Join-Path $deployRoot "..\..\ty_backend")).Path
if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $deployRoot "data"
}
$DataDir = [System.IO.Path]::GetFullPath($DataDir)

& (Join-Path $backendRoot "scripts\m4\start-local.ps1") `
    -ApiPort $ApiPort `
    -WebPort $WebPort `
    -DataDir $DataDir `
    -Python $Python `
    -Node $Node `
    -NoBrowser:$NoBrowser
exit $LASTEXITCODE
