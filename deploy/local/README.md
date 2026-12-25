# Local 一键启停与维护说明（v0.8.0 桌面发行版 / CLI 模式）

> 如需面向非技术用户的免环境安装包与系统托盘体验，请参阅 [desktop/README.md](../../desktop/README.md)。

v0.8.0 Local CLI 模式仅需本机 Python 与 Node.js 运行时，**无需 Docker、PostgreSQL、Redis、Celery Worker 或 Beat**。所有监听端口仅绑定回环地址（`127.0.0.1`），未配置大模型仍可阅读、记批注与写作。日常模型/API Key/功能开关、任务管理与基础维护均可直接在 Web 界面完成。

## 1. 前置准备

1. 已创建后端虚拟环境 `ty_backend/.venv`（Python 3.12+ 并安装依赖）。
2. 已安装 Node.js，并在 `ty_web/` 完成一次生产构建（v0.6.1 已移除 Google Fonts 外网依赖，支持断网构建）：
   ```powershell
   cd ty_web
   npm run build
   ```
3. 建议使用 PowerShell 7（`pwsh`）执行启动/停止/备份/恢复脚本；Windows PowerShell 5.1（`powershell.exe`）在捕获后端 `SAWarning` 时可能误将 stderr 警告视为异常。

## 2. 一键启动与停止

### 启动（或复用运行中实例）

```powershell
pwsh -File deploy/local/start.ps1
```

常用参数：

- `-DataDir <目录>`：指定数据目录（默认 `deploy/local/data`）。全新空目录会自动初始化数据库与本地所有者；**已有非空目录缺配对文件、版本落后或配置冲突时会明确报错，不会默建空库**。
- `-ApiPort <端口>`：API 回环端口（默认 `8101`）。
- `-WebPort <端口>`：Web 回环端口（默认 `8080`）。
- `-NoBrowser`：仅启动并就绪，不自动拉起浏览器（适合自动化脚本）。

重复执行 `start.ps1` 指向同一运行中的数据目录时，会**复用当前实例**（不重复拉起进程），直接签发新的一次性启动票据并打开浏览器。原始票据和 `SECRET_KEY` 不会写入日志或 `launcher-state.json`。

### 停止

```powershell
pwsh -File deploy/local/stop.ps1
# 指定自定义数据目录：
pwsh -File deploy/local/stop.ps1 -DataDir <目录>
```

停止顺序严格为：先停 Web 与 API 阻断新任务投递，再在宽限时间内等待本地任务执行器安全退出，最后清理临时票据与状态文件。仅停止本实例记录且校验匹配的进程，重复调用幂等。

## 3. Web 配置中心、任务中心与在线维护（v0.6.1）

- **模型与开关配置（免重启热生效）**：点击顶栏设置图标 → **「模型与开关」** Tab。覆盖项保存在 `<DataDir>/local-settings.json`（与 `local-secret.key` 同级），敏感密钥经当前 `SECRET_KEY` 派生的 Fernet 加密保存、界面永不回显明文。支持三态操作（覆盖、清除覆盖退回 `.env` 基底、显式置空屏蔽 `.env`）与 10 秒超时连通性探测；保存后 API 原地热生效，`local_runner` 在领取下一任务前自动同步。
  - 注意：`local-settings.json` 与 `local-secret.key` **不包含在业务库备份内**，换机恢复后需重新填入敏感密钥。
- **统一任务中心**：点击顶栏设置按钮旁的**「任务中心」**图标（有 `pending_reconcile` 待核对项时显示琥珀色提醒徽标）。聚合 6 类后台任务与 Local 串行队列位次，支持取消、重复计费二次确认重试以及核对后放弃（可释放卡住的播客槽位）。
- **运行态、索引与在线安全备份**：点击设置图标 → **「运行与维护」** Tab，查看执行器在线状态、数据目录空间分布与 FTS 检索模式；支持 FTS 检查/重建以及空闲时一键安全备份至 `<DataDir>/backups/backup-YYYYMMDD-HHMMSS`（产出与 `scripts.m5` 完全兼容并自动校验；存在运行中/取消中任务时返回 `409`）。恢复始终在离线状态下进行。

## 4. 一键备份与恢复脚本

### 离线安全备份（`deploy/local/backup.ps1`）

```powershell
pwsh -File deploy/local/backup.ps1
# 指定自定义数据目录 / 备份目录 / 先自动停止运行中实例：
pwsh -File deploy/local/backup.ps1 -DataDir <目录> -TargetDir <备份目录> -StopFirst
```

默认输出到 `<DataDir>\backups\backup-<yyyyMMdd-HHmmss>`，自动调用 `scripts.m5 backup` 与 `verify` 核验完整性与文件摘要。

### 离线恢复（`deploy/local/restore.ps1`）

```powershell
pwsh -File deploy/local/restore.ps1 -BackupDir "<备份目录>"
# 可选指定原数据目录、全新恢复目标目录，或先自动停止原实例：
pwsh -File deploy/local/restore.ps1 -BackupDir "<备份目录>" -DataDir <原目录> -TargetDir <全新目标目录> -StopFirst
```

- 恢复**绝不覆盖原数据目录**，目标必须位于原数据目录和备份目录之外且为空/不存在。
- 完整性核验通过后会自动冻结可能已计费的未决任务为 `pending_reconcile`，**恢复后启动不会自动重发付费请求**。
- 完成后按脚本提示执行 `pwsh -File deploy/local/start.ps1 -DataDir <目标目录>` 核验启动。
- **版本回退注意事项**：如需回退到旧版本程序，必须同时使用**匹配的旧程序与升级前备份的旧快照**；**快照生成之后的修改不会自动合并**。

## 5. 旧库升级（`0003_search` / `0005_local_owner` → v0.7.0 `0006_reader_annotations`）

> `v0.7.0` 新增 `reader_annotations` 表（SQLite 迁移头 `0006_reader_annotations`），`scripts.m5` 已兼容对缺少新表的旧库执行升级前安全备份与校验。

1. **停止旧服务与旧 Worker**，确保不再写入数据库。
2. **盘点未决任务**（只读）：
   ```powershell
   cd ty_backend
   $env:APP_PROFILE = "local"
   $env:DATABASE_URL = "sqlite+aiosqlite:///" + ($DataDir -replace "\\", "/") + "/ty-notebook.db"
   $env:TASK_FILE_ROOT = Join-Path $DataDir "files"
   .\.venv\Scripts\python.exe -m app.infrastructure.local_launcher pending-summary
   ```
3. **升级前全量备份**（数据库对 + `files/` 附件 + 校验清单）：
   ```powershell
   .\.venv\Scripts\python.exe -m scripts.m5 backup --source $DataDir --target $BackupDir --report $BackupReport
   ```
4. **执行显式升级**：
   ```powershell
   .\.venv\Scripts\python.exe -m app.infrastructure.database.migrate upgrade --require-profile local --backup-dir $DbBackupDir
   ```
5. **启动并确认所有者归属**：运行 `pwsh -File deploy/local/start.ps1 -DataDir $DataDir`。旧库未绑定所有者时不会自动接管首个用户，请在打开的页面中使用原账号登录后确认绑定。

## 6. 常用命令退出码

| 命令 | 0 | 1 | 2 |
|---|---|---|---|
| `local_launcher prepare/freeze-restored/pending-summary` | 成功 | 目录/版本/锁/归属阻断 | 参数或配置错误 |
| `scripts.m5 backup/restore/verify` | 成功 | 前置条件或完整性/篡改校验失败 | 参数或运行错误 |
| `start.ps1` / `stop.ps1` / `backup.ps1` / `restore.ps1` | 执行成功（或已停止） | 预检失败、端口/锁占用、目标冲突或校验失败 | 参数、缺少数据库/manifest 或运行时缺失 |
