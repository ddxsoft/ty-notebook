[CmdletBinding()]
param(
    [int]$ApiPort = 8101,
    [string]$DataDir = "",
    [string]$FileRoot = "",
    [string]$RedisUrl = "",
    [string]$Python = ""
)

# Start one isolated Local instance (API, solo Worker and Beat). Credentials
# and connection strings stay in the process environment; only the safe target
# fingerprint and PIDs are written to the launcher state file.
$ErrorActionPreference = "Stop"
$backendRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if ([string]::IsNullOrWhiteSpace($Python)) {
    $Python = Join-Path $backendRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python executable not found; pass -Python or create ty_backend/.venv"
}
if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $backendRoot "data\m4-local"
}
if ([string]::IsNullOrWhiteSpace($FileRoot)) {
    $FileRoot = Join-Path $DataDir "files"
}
if ([string]::IsNullOrWhiteSpace($RedisUrl)) {
    $RedisUrl = "redis://127.0.0.1:6379/0"
}
$DataDir = [System.IO.Path]::GetFullPath($DataDir)
$FileRoot = [System.IO.Path]::GetFullPath($FileRoot)
$logsDir = Join-Path $FileRoot "logs"
$celeryDir = Join-Path $FileRoot "celery"
New-Item -ItemType Directory -Force -Path $DataDir, $FileRoot, $logsDir, $celeryDir | Out-Null
$databasePath = Join-Path $DataDir "ty-notebook.db"
$redisBase = $RedisUrl -replace "/\d+(\?.*)?$", ""
if ([string]::IsNullOrWhiteSpace($redisBase)) {
    throw "RedisUrl is invalid"
}

$env:APP_PROFILE = "local"
$env:DATABASE_URL = "sqlite+aiosqlite:///" + ($databasePath -replace "\\", "/")
$env:TASK_FILE_ROOT = $FileRoot
$env:WRITING_EXPORT_DIR = Join-Path $FileRoot "exports"
$env:CELERY_BROKER_URL = $redisBase + "/0"
$env:CELERY_RESULT_BACKEND = $redisBase + "/1"
$env:CELERY_TASK_ALWAYS_EAGER = "FALSE"
Remove-Item Env:TASK_INSTANCE_ID -ErrorAction SilentlyContinue
Remove-Item Env:TASK_NAMESPACE_FINGERPRINT -ErrorAction SilentlyContinue

Push-Location $backendRoot
try {
    & $Python -m app.infrastructure.database.migrate init
    if ($LASTEXITCODE -ne 0) {
        throw "Local migration check failed with exit code $LASTEXITCODE"
    }
    & $Python -c "import os, redis; r=redis.Redis.from_url(os.environ['CELERY_BROKER_URL'], socket_connect_timeout=2, socket_timeout=2); raise SystemExit(0 if r.ping() else 1)"
    if ($LASTEXITCODE -ne 0) {
        throw "Redis is not reachable for the Local task instance"
    }
    $instanceId = (& $Python -m app.infrastructure.tasks.namespace --field instance-id).Trim()
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($instanceId)) {
        throw "Could not resolve the Local instance binding"
    }
    $env:TASK_INSTANCE_ID = $instanceId
    $manifestJson = & $Python -m app.infrastructure.tasks.namespace --json
    if ($LASTEXITCODE -ne 0) {
        throw "Task namespace verification failed"
    }
    $manifest = $manifestJson | ConvertFrom-Json
    $env:TASK_NAMESPACE_FINGERPRINT = [string]$manifest.fingerprint

    $api = Start-Process -FilePath $Python `
        -ArgumentList @("-m", "uvicorn", "app.app:app", "--host", "127.0.0.1", "--port", "$ApiPort", "--log-level", "info") `
        -WorkingDirectory $backendRoot `
        -RedirectStandardOutput (Join-Path $logsDir "api.out.log") `
        -RedirectStandardError (Join-Path $logsDir "api.err.log") `
        -PassThru -WindowStyle Hidden
    $workerArgs = @(
        "-m", "celery", "-A", "app.celery_app", "worker", "--loglevel=INFO",
        "--pool=solo", "--concurrency=1", "--queues", [string]$manifest.queue,
        "--hostname", [string]$manifest.worker_node,
        "--without-gossip", "--without-mingle", "--without-heartbeat"
    )
    $worker = Start-Process -FilePath $Python -ArgumentList $workerArgs `
        -WorkingDirectory $backendRoot `
        -RedirectStandardOutput (Join-Path $logsDir "worker.out.log") `
        -RedirectStandardError (Join-Path $logsDir "worker.err.log") `
        -PassThru -WindowStyle Hidden
    $beatArgs = @(
        "-m", "celery", "-A", "app.celery_app", "beat", "--loglevel=INFO",
        "--schedule", "`"$([string]$manifest.beat_schedule_file)`""
    )
    $beat = Start-Process -FilePath $Python -ArgumentList $beatArgs `
        -WorkingDirectory $backendRoot `
        -RedirectStandardOutput (Join-Path $logsDir "beat.out.log") `
        -RedirectStandardError (Join-Path $logsDir "beat.err.log") `
        -PassThru -WindowStyle Hidden
    $state = [ordered]@{
        profile = "local"
        api_url = "http://127.0.0.1:$ApiPort"
        api_pid = $api.Id
        worker_pid = $worker.Id
        beat_pid = $beat.Id
        instance_id = [string]$manifest.instance_id
        fingerprint = [string]$manifest.fingerprint
        queue = [string]$manifest.queue
        worker_node = [string]$manifest.worker_node
        beat_file = [string]$manifest.beat_schedule_file
        file_root = $FileRoot
    }
    $statePath = Join-Path $logsDir "launcher-state.json"
    $state | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath $statePath
    $state.state_file = $statePath
    [pscustomobject]$state
}
finally {
    Pop-Location
}
