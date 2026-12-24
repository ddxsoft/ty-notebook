[CmdletBinding()]
param(
    [int]$ApiPort = 8101,
    [string]$DataDir = "",
    [int]$RedisPort = 6381,
    [string]$Python = ""
)

# 薄启动脚本：只负责 Redis 与默认目录，其余复用 M4 的隔离启动器。
$ErrorActionPreference = "Stop"
$deployRoot = $PSScriptRoot
$backendRoot = (Resolve-Path (Join-Path $deployRoot "..\..\ty_backend")).Path
if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $deployRoot "data"
}
$DataDir = [System.IO.Path]::GetFullPath($DataDir)
$FileRoot = Join-Path $DataDir "files"
New-Item -ItemType Directory -Force -Path $DataDir, $FileRoot | Out-Null

$env:LOCAL_REDIS_PORT = "$RedisPort"
Push-Location $deployRoot
try {
    & docker compose -p m5-local -f (Join-Path $deployRoot "compose.yml") up -d redis
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose up redis failed with exit code $LASTEXITCODE"
    }
}
finally {
    Pop-Location
}

& (Join-Path $backendRoot "scripts\m4\start-local.ps1") `
    -ApiPort $ApiPort `
    -DataDir $DataDir `
    -FileRoot $FileRoot `
    -RedisUrl "redis://127.0.0.1:$RedisPort/0" `
    -Python $Python
exit $LASTEXITCODE
