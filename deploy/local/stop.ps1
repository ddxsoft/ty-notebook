[CmdletBinding()]
param(
    [string]$DataDir = "",
    [int]$GraceSeconds = 15
)

# Local 停止入口：先停 Web 与 API 阻断新投递，再等待本地任务执行器安全退出，只停止本实例进程。
$ErrorActionPreference = "Stop"
$deployRoot = $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $deployRoot "data"
}
$DataDir = [System.IO.Path]::GetFullPath($DataDir)
if (-not (Test-Path -LiteralPath $DataDir)) {
    throw "指定的数据目录不存在：$DataDir"
}

$statePath = Join-Path $DataDir "files\logs\launcher-state.json"
$launchPath = Join-Path $DataDir "ty-notebook.launch"

function Test-OwnedProcess {
    param(
        [int]$ProcessId,
        [string]$Pattern,
        [string]$ProcessName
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
        # Fallback when WMI/CIM is restricted.
    }
    return ($p.ProcessName -like "*$ProcessName*")
}

function Stop-OwnedProcess {
    param(
        [int]$ProcessId,
        [string]$Pattern,
        [string]$ProcessName,
        [int]$WaitSeconds = 5
    )
    if (-not (Test-OwnedProcess -ProcessId $ProcessId -Pattern $Pattern -ProcessName $ProcessName)) {
        return $false
    }
    try {
        Stop-Process -Id $ProcessId -ErrorAction SilentlyContinue
    }
    catch {}
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($null -eq (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) {
            return $true
        }
        Start-Sleep -Milliseconds 250
    }
    if (Test-OwnedProcess -ProcessId $ProcessId -Pattern $Pattern -ProcessName $ProcessName) {
        Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    }
    return $true
}

if (-not (Test-Path -LiteralPath $statePath)) {
    Remove-Item -LiteralPath $launchPath -Force -ErrorAction SilentlyContinue
    [pscustomobject][ordered]@{
        status = "already_stopped"
        data_dir = $DataDir
        stopped = @()
    }
    exit 0
}

$state = Get-Content -LiteralPath $statePath -Raw -Encoding utf8 | ConvertFrom-Json
$stopped = New-Object System.Collections.Generic.List[string]

# 1. Stop Web and API first to prevent new task submissions.
if (Stop-OwnedProcess -ProcessId ([int]$state.web_pid) -Pattern "next" -ProcessName "node" -WaitSeconds 5) {
    $stopped.Add("web:$($state.web_pid)")
}
if (Stop-OwnedProcess -ProcessId ([int]$state.api_pid) -Pattern "uvicorn" -ProcessName "python" -WaitSeconds 5) {
    $stopped.Add("api:$($state.api_pid)")
}

# 2. Stop local_runner with grace window.
if (Stop-OwnedProcess -ProcessId ([int]$state.runner_pid) -Pattern "local_runner" -ProcessName "python" -WaitSeconds $GraceSeconds) {
    $stopped.Add("runner:$($state.runner_pid)")
}

# 3. Clean up stale launch ticket and state file.
Remove-Item -LiteralPath $launchPath -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue

[pscustomobject][ordered]@{
    status = "stopped"
    data_dir = $DataDir
    instance_id = [string]$state.instance_id
    stopped = @($stopped)
}
exit 0
