# Server 部署演练入口

最小 Compose：一个应用容器（API + solo Worker + Beat，复用
`ty_backend/scripts/docker/entrypoint.sh`）+ PostgreSQL/pgvector + Redis。
旧 `.env` 不被读取或改写；只使用显式 `--env-file`。

## 准备

```powershell
Copy-Item ty_backend/.env.server.example ty_backend/.env.server
# 至少修改 SECRET_KEY；如沿用旧 PG，把 DATABASE_URL 保持为原连接串。
```

## 校验与启动

```powershell
docker compose -p m5-server `
  --env-file ty_backend/.env.server `
  -f deploy/server/compose.yml config --quiet
# 退出码 0 表示 Compose 定义与变量替换合法，不会启动容器

docker compose -p m5-server `
  --env-file ty_backend/.env.server `
  -f deploy/server/compose.yml up -d --build
# 应用容器启动时先执行 migrate init，再启动 API、Worker、Beat
```

容器内的 `DATABASE_URL` 指向 Compose 的 `db` 服务；宿主机旧 URL 仍可原样使用。
默认只绑定回环地址，端口由 `SERVER_API_PORT` / `SERVER_DB_PORT` 覆盖。

## 旧 PG 原地升级

```powershell
cd ty_backend
# 1) 保留原 DATABASE_URL，先在外部完成可恢复的 PG 备份；
# 2) 用匹配的旧应用与旧库配置确认可启动；
python -m app.infrastructure.database.migrate check --require-profile server
python -m app.infrastructure.database.migrate upgrade --require-profile server
```

`upgrade` 不删除数据库、不重建向量、不改授权；失败时停止并使用外部备份回滚到
原版本应用与旧库。RBAC、向量检索、Agent 状态和任务可用性由
`tests/m1/test_server.py`、`tests/m4/test_server_flow.py` 覆盖（需要隔离
PostgreSQL，命令见文件头）。

## 退出码

| 命令 | 0 | 非 0 |
|---|---|---|
| `docker compose config --quiet` | 定义合法 | 1 变量/语法错误 |
| `migrate check/upgrade --require-profile server` | 校验或升级成功 | 1 版本/连接/结构不符；2 参数错误 |
| `docker compose up -d` | 容器启动 | Docker 或镜像不可用 |

## 已验证边界

- 本页命令在离线环境做过 `config --quiet` 校验；`up` 需要本机已有
  `pgvector/pgvector` 与 `redis` 镜像。
- 旧 PG 原地升级需要真实外部备份，未在本次演练中执行的部分在
  `docs/verification/2026-12-24-v0.5.0-m5.md` 中标注为未执行。
