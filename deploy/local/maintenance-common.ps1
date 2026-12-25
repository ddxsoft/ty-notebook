# Shared helpers for the Windows PowerShell 5.1 and PowerShell 7 entry points.
$ErrorActionPreference = "Stop"
$BackendRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\..\ty_backend"))
$PythonExe = Join-Path $BackendRoot ".venv\Scripts\python.exe"

function Resolve-LocalDirectory([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { $Path = Join-Path $PSScriptRoot "data" }
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path).TrimEnd('\','/')
}

function Assert-LocalOffline([string]$Directory, [bool]$StopFirst) {
    $stateFile = Join-Path $Directory "files\logs\launcher-state.json"
    if (Test-Path -LiteralPath $stateFile -PathType Leaf) {
        $state = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        $live = @($state.web_pid, $state.api_pid, $state.runner_pid) | Where-Object {
            [int]$_ -gt 0 -and (Get-Process -Id ([int]$_) -ErrorAction SilentlyContinue)
        }
        if ($live) {
            if (-not $StopFirst) { throw "实例仍在运行，请先停止实例或加 -StopFirst。" }
            & (Join-Path $PSScriptRoot "stop.ps1") -DataDir $Directory | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "停止实例失败。" }
            foreach ($processId in $live) {
                if (Get-Process -Id $processId -ErrorAction SilentlyContinue) { throw "实例仍在运行，请确认进程已退出。" }
            }
        }
    }
    $lock = Join-Path $Directory "ty-notebook.runner.lock"
    if (Test-Path -LiteralPath $lock) {
        try { [IO.File]::Open($lock, "Open", "ReadWrite", "None").Dispose() }
        catch { throw "执行器仍在运行或锁文件不可用，请先停止实例。" }
    }
}

function Invoke-LocalTransfer([string]$Command, [string]$Source, [string]$Target) {
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
        Write-Warning "未找到后端虚拟环境。"
        exit 2
    }
    $report = [IO.Path]::GetTempFileName()
    Push-Location -LiteralPath $BackendRoot
    try {
        & $PythonExe -X utf8 -s -B -m scripts.m5 $Command --source $Source --target $Target --report $report
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        $result = Get-Content -LiteralPath $report -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($Command -eq "backup") {
            & $PythonExe -X utf8 -s -B -m scripts.m5 verify --target $Target --report $report
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
        return $result
    } finally {
        Pop-Location
        [IO.File]::Delete($report)
    }
}
