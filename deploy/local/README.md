# Local 一键启停与维护说明（v0.6.0 轻舟版）

v0.6.0 Local 模式仅需本机 Python 与 Node.js 运行时，**无需 Docker、PostgreSQL、Redis、Celery Worker 或 Beat**。所有监听端口仅绑定回环地址（`127.0.0.1`），未配置大模型仍可阅读、记笔记与写作。

## 1. 前置准备

1. 已创建后端虚拟环境 `ty_backend/.venv`（Python 3.12+ 并安装依赖）。
2. 已安装 Node.js，并在 `ty_web/` 完成一次生产构建：
   ```powershell
   cd ty_web
   npm run build
   ```

## 2. 一键启动与停止

### 启动（或复用运行中实例）

```powershell
powershell -File deploy/local/start.ps1
```

常用参数：

- `-DataDir <目录>`：指定数据目录（默认 `deploy/local/data`）。全新空目录会自动初始化数据库与本地所有者；**已有非空目录缺配对文件、版本落后或配置冲突时会明确报错，不会默建空库**。
- `-ApiPort <端口>`：API 回环端口（默认 `8101`）。
- `-WebPort <端口>`：Web 回环端口（默认 `8080`）。
- `-NoBrowser`：仅启动并就绪，不自动拉起浏览器（适合自动化脚本）。

重复执行 `start.ps1` 指向同一运行中的数据目录时，会**复用当前实例**（不重复拉起进程），直接签发新的一次性启动票据并打开浏览器。原始票据和 `SECRET_KEY` 不会写入日志或 `launcher-state.json`。

### 停止

```powershell
powershell -File deploy/local/stop.ps1
# 指定自定义数据目录：
powershell -File deploy/local/stop.ps1 -DataDir <目录>
```

停止顺序严格为：先停 Web 与 API 阻断新任务投递，再在宽限时间内等待本地任务执行器安全退出，最后清理临时票据与状态文件。仅停止本实例记录且校验匹配的进程，重复调用幂等。

## 3. 旧库升级（如 v0.5.0 `0003_search` → v0.6.0 `0005_local_owner`）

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
5. **启动并确认所有者归属**：运行 `deploy/local/start.ps1 -DataDir $DataDir`。旧库未绑定所有者时不会自动接管首个用户，请在打开的页面中使用原账号登录后确认绑定。

## 4. 快照恢复与回退

1. **先停止当前实例**：`deploy/local/stop.ps1 -DataDir $DataDir`。
2. **恢复到全新目录并自动核验与冻结**：
   ```powershell
   cd ty_backend
   .\.venv\Scripts\python.exe -m scripts.m5 restore --source $BackupDir --target $RestoredDir --report $RestoreReport
   ```
   - `restore` 只写入全新空目录，**保留原目录不动以便随时切回**。
   - 完整性与文件摘要核验通过后，若快照包含 `local_executions` 表，会自动在持有实例锁的情况下将可能已计费的排队/中断任务冻结为 `pending_reconcile`，**恢复后启动不会自动重发付费请求**（报告中会记录 `frozen_tasks` 计数）。
3. **验证无误后切换目录**：使用 `deploy/local/start.ps1 -DataDir $RestoredDir` 打开核对原内容、附件及待核验任务，确认无误后再归档旧目录。
4. **版本回退注意事项**：如需回退到旧版本程序，必须同时使用**匹配的旧程序与升级前备份的旧快照**；**快照生成之后的修改不会自动合并**。

## 5. 常用命令退出码

| 命令 | 0 | 1 | 2 |
|---|---|---|---|
| `local_launcher prepare/freeze-restored/pending-summary` | 成功 | 目录/版本/锁/归属阻断 | 参数或配置错误 |
| `scripts.m5 backup/restore/verify` | 成功 | 前置条件或完整性/篡改校验失败 | 参数或运行错误 |
| `start.ps1` / `stop.ps1` | 启停成功（或已停止） | 预检失败、端口占用或进程异常 | 参数或运行时缺失 |
