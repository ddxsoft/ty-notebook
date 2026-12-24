# Local 部署演练入口

只启动 Redis；API、Worker、Beat 仍在本机进程运行。默认端口都绑定回环地址，
容器名由 Compose 项目名生成，不使用固定 `container_name`。

## 仅启动 Redis

```powershell
docker compose -p m5-local -f deploy/local/compose.yml up -d redis
# 退出码 0；随后可用容器内 redis-cli 验证：
docker compose -p m5-local -f deploy/local/compose.yml exec -T redis redis-cli ping
# 期望输出 PONG
```

可用 `LOCAL_REDIS_PORT`（默认 6381）与 `LOCAL_REDIS_IMAGE`（默认 `redis:7`）覆盖。

## 初始化并检查一个全新目录

```powershell
cd ty_backend
$data = Join-Path $env:TEMP "m5-local-drill"
$env:APP_PROFILE = "local"
$env:DATABASE_URL = "sqlite+aiosqlite:///" + (Join-Path $data "ty-notebook.db")
$env:TASK_FILE_ROOT = Join-Path $data "files"
New-Item -ItemType Directory -Force -Path $env:TASK_FILE_ROOT | Out-Null
python -m app.infrastructure.database.migrate init --require-profile local
python -m app.infrastructure.database.migrate check --require-profile local
```

两条命令的退出码都应为 `0`；`init` 会同时写入业务库、检查点文件与实例 ID。
未配置 `EMBEDDING_MODEL`、没有 PostgreSQL 连接时也应成功。

## 重启与搜索

```powershell
powershell -File deploy/local/start.ps1 -ApiPort 8101 -DataDir $data
# 重启：停止进程后重复同一命令
```

`start.ps1` 复用 `ty_backend/scripts/m4/start-local.ps1`，依次执行迁移检查、
实例命名空间校验，再启动 API、solo Worker 与 Beat。保存与检索的共享业务
场景由 `ty_backend/tests/m4/test_local_flow.py` 覆盖（SQLite 真实文件库）。

## 退出码

| 命令 | 0 | 非 0 |
|---|---|---|
| `migrate init/check` | 初始化/校验成功 | 1 数据或绑定不符；2 参数/配置错误 |
| `docker compose up` | 容器已启动 | Docker 不可用或镜像缺失 |
| `start-local.ps1` | API、Worker、Beat 均就绪 | 迁移、Redis 或命名空间校验失败 |
