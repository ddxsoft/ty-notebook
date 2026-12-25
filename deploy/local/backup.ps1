[CmdletBinding()]
param([string]$DataDir = "", [string]$TargetDir = "", [switch]$StopFirst)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "maintenance-common.ps1")

try {
    $DataDir = Resolve-LocalDirectory $DataDir
    if (-not (Test-Path -LiteralPath (Join-Path $DataDir "ty-notebook.db") -PathType Leaf)) {
        Write-Warning "未找到 Local 数据库。"
        exit 2
    }
    if (!$TargetDir) {
        $base = Join-Path $DataDir ("backups\backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
        $TargetDir = $base
        $seq = 1
        while (Test-Path -LiteralPath $TargetDir) { $seq++; $TargetDir = "$base-$seq" }
    }
    $TargetDir = Resolve-LocalDirectory $TargetDir
    if ($TargetDir -eq $DataDir -or ($TargetDir + '\').StartsWith(($DataDir + '\files\'), [StringComparison]::OrdinalIgnoreCase)) {
        throw "备份目标不能位于业务文件目录内。"
    }
    Assert-LocalOffline $DataDir $StopFirst
    $report = Invoke-LocalTransfer "backup" $DataDir $TargetDir
    Write-Output "备份校验通过，版本 $($report.schema_version)，附件 $($report.files) 个。备份目录 $TargetDir"
} catch { Write-Warning $_.Exception.Message; exit 1 }
exit 0
