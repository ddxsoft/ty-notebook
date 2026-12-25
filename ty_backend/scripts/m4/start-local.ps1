[CmdletBinding()]
param(
    [int]$ApiPort = 8101,
    [int]$WebPort = 8080,
    [string]$DataDir = "",
    [string]$FileRoot = "",
    [string]$Python = "",
    [string]$Node = "",
    [switch]$NoBrowser,
    [int]$ReadyTimeoutSeconds = 60
)

# Start one isolated brokerless Local instance (API, Local runner, and Web).
# Tickets and secrets stay out of logs and launcher-state.json.
$ErrorActionPreference = "Stop"
$backendRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$repoRoot = (Resolve-Path (Join-Path $backendRoot "..")).Path
$webRoot = (Resolve-Path (Join-Path $repoRoot "ty_web")).Path

if ([string]::IsNullOrWhiteSpace($Python)) {
    $Python = Join-Path $backendRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python)) {
    throw "未找到 Python 可执行文件；请传入 -Python 或先创建 ty_backend/.venv"
}

if ([string]::IsNullOrWhiteSpace($Node)) {
    $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
    if ($null -eq $nodeCmd) {
        throw "未找到 Node.js 可执行文件；请安装 Node.js 或传入 -Node"
    }
    $Node = $nodeCmd.Source
}
if (-not (Test-Path -LiteralPath $Node)) {
    throw "指定的 Node.js 路径不存在：$Node"
}

$nextBin = Join-Path $webRoot "node_modules\next\dist\bin\next"
if (-not (Test-Path -LiteralPath (Join-Path $webRoot ".next")) -or -not (Test-Path -LiteralPath $nextBin)) {
    throw "未找到 Web 生产构建（ty_web/.next）或 next 可执行入口；请先在 ty_web 目录运行 npm run build"
}

if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $backendRoot "data\local"
}
$DataDir = [System.IO.Path]::GetFullPath($DataDir)
if ([string]::IsNullOrWhiteSpace($FileRoot)) {
    $FileRoot = Join-Path $DataDir "files"
}
$FileRoot = [System.IO.Path]::GetFullPath($FileRoot)
$logsDir = Join-Path $FileRoot "logs"
$statePath = Join-Path $logsDir "launcher-state.json"
$databasePath = Join-Path $DataDir "ty-notebook.db"
$secretPath = Join-Path $DataDir "local-secret.key"

function Test-LocalProcessAlive {
    param(
        [int]$ProcessId,
        [string]$Pattern,
        [string]$ProcessName = ""
    )
    if ($ProcessId -le 0) {
        return $false
    }
    $p = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -eq $p) {
        return $false
    }
    try {
        $cim = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction Stop
        if ($null -ne $cim -and -not [string]::IsNullOrWhiteSpace([string]$cim.CommandLine)) {
            return ([string]$cim.CommandLine -like "*$Pattern*")
        }
    }
    catch {
        # Fallback when WMI/CIM is restricted in the current session.
    }
    if (-not [string]::IsNullOrWhiteSpace($ProcessName)) {
        return ($p.ProcessName -like "*$ProcessName*")
    }
    return $true
}

function Test-LoopbackPortFree {
    param([int]$Port)
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
        $listener.Start()
        return $true
    }
    catch {
        return $false
    }
    finally {
        if ($null -ne $listener) {
            $listener.Stop()
        }
    }
}

function Get-HttpStatusCode {
    param([string]$Url)
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Method = "GET"
        $req.Timeout = 2000
        $req.AllowAutoRedirect = $false
        $resp = $req.GetResponse()
        try {
            return [int]$resp.StatusCode
        }
        finally {
            $resp.Close()
        }
    }
    catch [System.Net.WebException] {
        if ($null -ne $_.Exception.Response) {
            try {
                return [int]$_.Exception.Response.StatusCode
            }
            finally {
                $_.Exception.Response.Close()
            }
        }
        return 0
    }
    catch {
        return 0
    }
}

function Wait-ForHttpReady {
    param(
        [string]$Url,
        [System.Diagnostics.Process]$Process,
        [int[]]$ExpectedCodes,
        [int]$TimeoutSeconds,
        [string]$Label,
        [string]$ErrLogPath
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($Process.HasExited) {
            $tail = ""
            if (Test-Path -LiteralPath $ErrLogPath) {
                $tail = (Get-Content -LiteralPath $ErrLogPath -Tail 20 -ErrorAction SilentlyContinue) -join "`n"
            }
            throw "$Label 启动失败（提前退出，退出码 $($Process.ExitCode)）。$tail"
        }
        $code = Get-HttpStatusCode -Url $Url
        if ($ExpectedCodes -contains $code) {
            return
        }
        Start-Sleep -Milliseconds 300
    }
    throw "$Label 在 ${TimeoutSeconds}s 内未就绪：$Url"
}

function New-RandomSecret {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLowerInvariant()
}

function Set-LocalRuntimeEnv {
    param(
        [string]$ApiUrlValue,
        [string]$WebUrlValue,
        [string]$SecretValue
    )
    $env:APP_PROFILE = "local"
    $env:DATABASE_URL = "sqlite+aiosqlite:///" + ($databasePath -replace "\\", "/")
    $env:TASK_FILE_ROOT = $FileRoot
    $env:WRITING_EXPORT_DIR = Join-Path $FileRoot "exports"
    $env:AUTH_TYPE = if ([string]::IsNullOrWhiteSpace($env:AUTH_TYPE)) { "JWT" } else { $env:AUTH_TYPE }
    $env:SECRET_KEY = $SecretValue
    $env:DEV_AUTO_USER = "FALSE"
    $env:DEV_AUTO_WRITE_FRONTEND_ENV = "FALSE"
    $env:BACKEND_URL = $ApiUrlValue
    $env:NEXT_FRONTEND_URL = $WebUrlValue
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    Remove-Item Env:TASK_INSTANCE_ID -ErrorAction SilentlyContinue
    Remove-Item Env:TASK_NAMESPACE_FINGERPRINT -ErrorAction SilentlyContinue
}

# 1. Check whether this DataDir already has a live instance.
if (Test-Path -LiteralPath $statePath) {
    $existing = $null
    try {
        $existing = Get-Content -LiteralPath $statePath -Raw -Encoding utf8 | ConvertFrom-Json
    }
    catch {
        $existing = $null
    }
    if ($null -ne $existing) {
        $apiAlive = Test-LocalProcessAlive -ProcessId ([int]$existing.api_pid) -Pattern "uvicorn" -ProcessName "python"
        $runnerAlive = Test-LocalProcessAlive -ProcessId ([int]$existing.runner_pid) -Pattern "local_runner" -ProcessName "python"
        $webAlive = Test-LocalProcessAlive -ProcessId ([int]$existing.web_pid) -Pattern "next" -ProcessName "node"
        if ($apiAlive -and $runnerAlive -and $webAlive) {
            $apiCode = Get-HttpStatusCode -Url "$($existing.api_url)/api/v1/system/capabilities"
            $webCode = Get-HttpStatusCode -Url "$($existing.web_url)/"
            if (($apiCode -eq 401 -or $apiCode -eq 200) -and ($webCode -ge 200 -and $webCode -lt 500)) {
                $existingSecret = $env:SECRET_KEY
                if ([string]::IsNullOrWhiteSpace($existingSecret) -and (Test-Path -LiteralPath $secretPath)) {
                    $existingSecret = (Get-Content -LiteralPath $secretPath -Raw -Encoding utf8).Trim()
                }
                if ([string]::IsNullOrWhiteSpace($existingSecret)) {
                    throw "无法复用运行中实例：缺少 SECRET_KEY 或 $secretPath"
                }
                Set-LocalRuntimeEnv -ApiUrlValue ([string]$existing.api_url) -WebUrlValue ([string]$existing.web_url) -SecretValue $existingSecret
                Push-Location $backendRoot
                try {
                    $ticket = (& $Python -s -B -m app.infrastructure.local_launcher issue-ticket).Trim()
                    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($ticket)) {
                        throw "复用实例时签发一次性启动票据失败"
                    }
                }
                finally {
                    Pop-Location
                }
                if (-not $NoBrowser) {
                    Start-Process ("$($existing.web_url)/#ticket=$ticket") | Out-Null
                }
                return [pscustomobject][ordered]@{
                    profile = "local"
                    reused = $true
                    instance_id = [string]$existing.instance_id
                    data_dir = $DataDir
                    file_root = [string]$existing.file_root
                    api_url = [string]$existing.api_url
                    web_url = [string]$existing.web_url
                    api_pid = [int]$existing.api_pid
                    runner_pid = [int]$existing.runner_pid
                    web_pid = [int]$existing.web_pid
                    state_file = $statePath
                }
            }
        }
        if ($apiAlive -or $runnerAlive -or $webAlive) {
            throw "检测到数据目录 $DataDir 存在残缺运行实例，请先运行 deploy/local/stop.ps1 -DataDir `"$DataDir`" 后重试"
        }
        Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
    }
}

# 2. Prepare secret in memory first (do not write to disk before directory preflight passes).
$secretToPersist = $null
$runtimeSecret = $env:SECRET_KEY
if ([string]::IsNullOrWhiteSpace($runtimeSecret)) {
    if (Test-Path -LiteralPath $secretPath) {
        $runtimeSecret = (Get-Content -LiteralPath $secretPath -Raw -Encoding utf8).Trim()
    }
    else {
        $runtimeSecret = New-RandomSecret
        $secretToPersist = $runtimeSecret
    }
}

$apiUrl = "http://127.0.0.1:$ApiPort"
$webUrl = "http://127.0.0.1:$WebPort"
Set-LocalRuntimeEnv -ApiUrlValue $apiUrl -WebUrlValue $webUrl -SecretValue $runtimeSecret

# 3. Preflight / initialize database & local owner (rejects dirty dirs & unupgraded DBs).
Push-Location $backendRoot
try {
    $prepLines = & $Python -s -B -m app.infrastructure.local_launcher prepare --data-dir $DataDir --allow-init 2>&1
    $prepExit = $LASTEXITCODE
}
finally {
    Pop-Location
}
if ($prepExit -ne 0) {
    $errText = ($prepLines | ForEach-Object { [string]$_ }) -join "`n"
    throw "Local 预检失败（退出码 $prepExit）：$errText"
}
$jsonLine = ($prepLines | ForEach-Object { [string]$_ } | Where-Object { $_.TrimStart().StartsWith("{") } | Select-Object -Last 1)
if ([string]::IsNullOrWhiteSpace($jsonLine)) {
    throw "Local 预检未返回有效 JSON 摘要"
}
$prep = $jsonLine | ConvertFrom-Json
$instanceId = [string]$prep.instance_id
if ([string]::IsNullOrWhiteSpace($instanceId)) {
    throw "无法解析 Local 实例 ID"
}

if ($null -ne $secretToPersist) {
    Set-Content -LiteralPath $secretPath -Value $secretToPersist -Encoding ascii -NoNewline
}
New-Item -ItemType Directory -Force -Path $logsDir | Out-Null

# 4. Verify loopback ports are free.
if (-not (Test-LoopbackPortFree -Port $ApiPort)) {
    throw "端口 127.0.0.1:$ApiPort 已被占用，请更换 -ApiPort 或停止占用进程"
}
if (-not (Test-LoopbackPortFree -Port $WebPort)) {
    throw "端口 127.0.0.1:$WebPort 已被占用，请更换 -WebPort 或停止占用进程"
}

$started = New-Object System.Collections.Generic.List[System.Diagnostics.Process]
try {
    # 5. Start API and wait until ready (401 on authenticated capabilities endpoint).
    $apiErrLog = Join-Path $logsDir "api.err.log"
    $api = Start-Process -FilePath $Python `
        -ArgumentList @("-m", "uvicorn", "app.app:app", "--host", "127.0.0.1", "--port", "$ApiPort", "--log-level", "info") `
        -WorkingDirectory $backendRoot `
        -RedirectStandardOutput (Join-Path $logsDir "api.out.log") `
        -RedirectStandardError $apiErrLog `
        -PassThru -WindowStyle Hidden
    $started.Add($api)
    Wait-ForHttpReady -Url "$apiUrl/api/v1/system/capabilities" -Process $api -ExpectedCodes @(200, 401) -TimeoutSeconds $ReadyTimeoutSeconds -Label "Local API" -ErrLogPath $apiErrLog

    # 6. Start Local task runner (single consumer per data directory).
    $runnerErrLog = Join-Path $logsDir "runner.err.log"
    $runner = Start-Process -FilePath $Python `
        -ArgumentList @("-m", "app.infrastructure.tasks.local_runner") `
        -WorkingDirectory $backendRoot `
        -RedirectStandardOutput (Join-Path $logsDir "runner.out.log") `
        -RedirectStandardError $runnerErrLog `
        -PassThru -WindowStyle Hidden
    $started.Add($runner)
    Start-Sleep -Milliseconds 1200
    if ($runner.HasExited) {
        $tail = ""
        if (Test-Path -LiteralPath $runnerErrLog) {
            $tail = (Get-Content -LiteralPath $runnerErrLog -Tail 20 -ErrorAction SilentlyContinue) -join "`n"
        }
        throw "Local 任务执行器启动失败（退出码 $($runner.ExitCode)）。$tail"
    }

    # 7. Start Web using the same production build with Local runtime config.
    $prevLocalId = $env:LOCAL_INSTANCE_ID
    $env:LOCAL_INSTANCE_ID = $instanceId
    try {
        $webErrLog = Join-Path $logsDir "web.err.log"
        $web = Start-Process -FilePath $Node `
            -ArgumentList @($nextBin, "start", "-H", "127.0.0.1", "-p", "$WebPort") `
            -WorkingDirectory $webRoot `
            -RedirectStandardOutput (Join-Path $logsDir "web.out.log") `
            -RedirectStandardError $webErrLog `
            -PassThru -WindowStyle Hidden
        $started.Add($web)
    }
    finally {
        if ($null -eq $prevLocalId) {
            Remove-Item Env:LOCAL_INSTANCE_ID -ErrorAction SilentlyContinue
        }
        else {
            $env:LOCAL_INSTANCE_ID = $prevLocalId
        }
    }
    Wait-ForHttpReady -Url "$webUrl/" -Process $web -ExpectedCodes @(200, 301, 302, 307, 308) -TimeoutSeconds $ReadyTimeoutSeconds -Label "Local Web" -ErrLogPath $webErrLog

    # 8. Persist safe launcher state (never contains ticket or SECRET_KEY).
    $state = [ordered]@{
        profile = "local"
        instance_id = $instanceId
        data_dir = $DataDir
        file_root = $FileRoot
        api_url = $apiUrl
        web_url = $webUrl
        api_pid = $api.Id
        runner_pid = $runner.Id
        web_pid = $web.Id
        started_at = (Get-Date).ToUniversalTime().ToString("o")
    }
    $state | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath $statePath

    # 9. Mint one-use launch ticket AFTER API startup (API lifespan clears old tickets).
    Push-Location $backendRoot
    try {
        $ticket = (& $Python -s -B -m app.infrastructure.local_launcher issue-ticket).Trim()
        if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($ticket)) {
            throw "签发一次性启动票据失败"
        }
    }
    finally {
        Pop-Location
    }

    if ([string]$prep.owner_status -eq "owner_confirmation_required") {
        Write-Warning "检测到旧库尚未绑定本地所有者，请在打开的页面中使用原账号登录确认归属。"
    }
    if (-not $NoBrowser) {
        Start-Process ("$webUrl/#ticket=$ticket") | Out-Null
    }

    [pscustomobject][ordered]@{
        profile = "local"
        reused = $false
        instance_id = $instanceId
        owner_status = [string]$prep.owner_status
        data_dir = $DataDir
        file_root = $FileRoot
        api_url = $apiUrl
        web_url = $webUrl
        api_pid = $api.Id
        runner_pid = $runner.Id
        web_pid = $web.Id
        state_file = $statePath
    }
}
catch {
    foreach ($proc in $started) {
        if ($null -ne $proc -and -not $proc.HasExited) {
            try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch {}
        }
    }
    Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
    throw
}
