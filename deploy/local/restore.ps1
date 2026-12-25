[CmdletBinding()]
param([Parameter(Mandatory)][string]$BackupDir, [string]$TargetDir = "", [string]$DataDir = "", [switch]$StopFirst)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "maintenance-common.ps1")

try {
    $DataDir = Resolve-LocalDirectory $DataDir
    $BackupDir = Resolve-LocalDirectory $BackupDir
    if (-not (Test-Path -LiteralPath (Join-Path $BackupDir "manifest.json") -PathType Leaf)) {
        Write-Warning "备份目录缺少 manifest.json。"
        exit 2
    }
    if (!$TargetDir) { $TargetDir = $DataDir + "-restored-" + (Get-Date -Format "yyyyMMdd-HHmmss") }
    $TargetDir = Resolve-LocalDirectory $TargetDir
    foreach ($protected in @($DataDir, $BackupDir)) {
        if (($TargetDir + '\').StartsWith(($protected + '\'), [StringComparison]::OrdinalIgnoreCase)) {
            throw "恢复目标必须位于原数据目录和备份目录之外。"
        }
    }
    if (Test-Path -LiteralPath $TargetDir) { throw "目标已存在，请指定新的恢复目录。" }
    Assert-LocalOffline $DataDir $StopFirst
    $report = Invoke-LocalTransfer "restore" $BackupDir $TargetDir
    Write-Output "恢复已完成，原目录保留未改。快照后的修改不会自动合并。待核对任务 $($report.pending_reconcile_total) 项。"
    Write-Output "请使用 .\deploy\local\start.ps1 -DataDir '$($TargetDir.Replace("'","''"))' 核验启动。"
} catch { Write-Warning $_.Exception.Message; exit 1 }
exit 0
