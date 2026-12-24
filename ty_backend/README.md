# Taiyi Backend (ty_backend)

Taiyi 的后端服务，基于 FastAPI + PostgreSQL (pgvector) + Celery + Redis，提供搜索、对话、播客等能力。当前版本 **v0.2.0**，已完成 DeepAgents M4（研究子代理、Skills 渐进式披露、跨会话长期记忆与可观测性）封版。

## M4 运行时与能力

- **DeepAgents >= 0.7 + LangGraph 1.x + LangChain 1.x**：当前环境验证 DeepAgents `0.7.54`、LangGraph `1.3.5`、LangChain `1.7.1`。
  - Checkpointer 使用独立 `AsyncConnectionPool` + `AsyncPostgresSaver`，支持并发流式会话持久化。
  - 对话任务通过多模式 `astream(..., stream_mode=["messages", "updates", "custom"])` 汇总模型 token、工具调用、ZenKB 指标与引用映射。
  - 请求级上下文通过 `TaiyiContext` 与 `ToolRuntime` 注入，不写入会话 checkpoint。
- **`zenkb_researcher` 子代理**：`app/agents/new_chat/subagents.py` 用 `create_agent(..., context_schema=TaiyiContext)` 预编译为 `CompiledSubAgent`。它只暴露 `search_zenkb`、`expand_zenkb_chunk`、`read_zenkb_document` 三个只读工具，在隔离消息上下文内执行多跳检索，与父级共享 `CitationRegistry`，并优先使用 `LLM_RESEARCH_MODEL`。
- **Skills 渐进式披露**：`app/agents/new_chat/skills/` 内置 `zenkb-evidence-research` 与 `podcast-briefing`。`CompositeBackend` 将 `/skills/` 路由到组合式 `ReadOnlySkillsBackend`（虚拟模式 `FilesystemBackend`，所有写/改/删/上传均返回 `permission_denied`），同时工具层 `FilesystemPermission` 拒绝 `/skills/**` 写操作。
- **长期记忆**：启用后 `/memories/` 路由到 `StoreBackend(namespace=taiyi_memory_namespace, store=...)`，所有存取按 `("spaces", search_space_id, "users", user_id, "memories")` 严格隔离。存储后端为 `AsyncPostgresStore`，使用独立 `row_factory=dict_row` 连接池；默认关闭。
- **前端可观测性**：`data-subagent-status` SSE 帧包含 `{"type": "subagent_status", "name": "zenkb_researcher", "status": "running"|"completed", "summary"?: "..."}`；思考步骤面板展示运行/完成徽章与调研摘要。

## 目录结构

- `app/`：核心业务代码（API、服务、Agent、检索、任务、DB）。
- `app/agents/new_chat/`：DeepAgent 工厂、上下文、中间件、后端路由、研究子代理、技能与长期记忆。
- `app/routes/`：REST API 路由入口。
- `app/tasks/`、`app/celery_app.py`：异步任务与调度。
- `alembic/`：数据库迁移。
- `scripts/docker/entrypoint.sh`：启动 API + Celery worker + beat。
- `tests/`：M1–M4 单元与离线集成验收测试。

## 依赖

- Python 3.12
- PostgreSQL 16 + pgvector（长期记忆与 Checkpoint 均依赖 PostgreSQL）
- Redis 7
- FFmpeg（播客/音频能力）
- 可选：本地 ZenKB 服务（默认地址 `http://127.0.0.1:8768`，Consumer Contract 3.x）

## 快速开始（本地）

### 1. 启动依赖服务

如已安装 Docker Desktop，可使用仓库内 `docker-compose.yml`：

```bash
docker compose up -d
```

也可使用已有 PostgreSQL、Redis 实例，并在 `.env` 中修改连接串。默认示例为 PostgreSQL `localhost:5433`、Redis `localhost:6380`。

### 2. 配置环境变量

```bash
cp .env.example .env
```

按需设置 `DATABASE_URL`、`LLM_MODEL`、`LLM_API_KEY`、`EMBEDDING_MODEL`、`SECRET_KEY` 等；所有 M4 开关见下方表格。

### 3. 安装依赖

仓库包含 `uv.lock`，建议使用 `uv`：

```bash
uv sync
```

### 4. 执行数据库迁移

```bash
uv run alembic upgrade head
```

迁移为空间表补充三态 `zenkb_collection_ids` 字段，并包含 M3/M4 所需结构。长期记忆的 LangGraph Store 表在启动时设置 `LONG_TERM_MEMORY_ENABLED=TRUE` 后自动 `setup()`；关闭时不会连接或建表。

### 5. 启动服务

```bash
uv run python main.py --reload
```

Celery worker / beat：

```bash
uv run celery -A app.celery_app worker --loglevel=info
uv run celery -A app.celery_app beat --loglevel=info
```

容器内一键启动 API + worker + beat：

```bash
bash scripts/docker/entrypoint.sh
```

## ZenKB 方案 A 接入

1. 启动 ZenKB 服务，默认监听 `http://127.0.0.1:8768`；确认契约版本为 3.x 且已为消费端签发只读 token。
2. 在 `.env` 中配置：

   | 变量 | 说明 |
   | --- | --- |
   | `ZENKB_ENABLED` | 全局总开关，默认 `FALSE` |
   | `ZENKB_BASE_URL` | ZenKB 基址，默认 `http://127.0.0.1:8768` |
   | `ZENKB_API_TOKEN` | Consumer token |
   | `ZENKB_COLLECTION_IDS` | 可选全局默认集合白名单，逗号分隔 UUID |
   | `ZENKB_SEARCH_DEADLINE_MS` | 检索超时（1000–30000 ms），默认 `12000` |
   | `ZENKB_ALLOW_DEGRADED` | 允许降级 RRF 结果，默认 `TRUE` |

3. 执行 `uv run alembic upgrade head`。
4. 空间表 `search_spaces.zenkb_collection_ids` 为三态配置：
   - `NULL`：继承全局；若全局白名单为空，则允许 ZenKB 返回的全部活跃已授权集合。
   - `[]`：显式禁用该空间的 ZenKB（即使全局已开启）。
   - 非空 UUID 列表：仅使用与全局授权/活跃集合的交集；不存在的或过期 ID 会被忽略。工具若请求白名单外的集合会被拒绝。

启用后：主 Agent 会动态获得 ZenKB 只读工具与 collection 目录说明；在合适的多跳问题上可通过 `task(subagent_type="zenkb_researcher", ...)` 委派。引用以 `[citation:zk-N]` 短句柄返回并存入引用映射供点击验签；本地知识库仍使用 `[citation:123]`。

## M4 功能开关

| 环境变量 | 默认 | 行为 |
| --- | --- | --- |
| `DEEPAGENT_SUBAGENT_ENABLED` | `TRUE` | 注册 `zenkb_researcher` 子代理。关闭时不注册；ZenKB 对当前空间不可用时会隐藏 `task` 与 ZenKB 工具，避免无效委派。 |
| `LLM_RESEARCH_MODEL` | 空 | 研究子代理专用模型。为空时复用主 `LLM_MODEL`；沿用当前 provider 路由（Anthropic 或 OpenAI 兼容）。 |
| `LLM_RESEARCH_TEMPERATURE` | `0.1` | 研究子代理温度。 |
| `SKILLS_ENABLED` | `TRUE` | 启用 `/skills/` 只读路由、`SkillsMiddleware` 渐进式披露与 `/skills/**` 写入拒绝规则。 |
| `LONG_TERM_MEMORY_ENABLED` | `FALSE` | 启用 `/memories/` 路由、`AsyncPostgresStore` 独立连接池及动态记忆指引。 |
| `STORE_POOL_MAX_SIZE` | `5` | 长期记忆连接池最大连接数，独立于 Checkpointer 连接池。 |

长期记忆指引要求只记录用户明确表达的长期研究偏好、术语约定或项目事实；禁止存储密码、API key、token 等敏感凭据，并要求先读取 `/memories/` 再声称“记得”。

## 灰度发布与回滚

推荐配置切换顺序（修改 `.env` 后重启后端）：

1. 全关闭基线：`ZENKB_ENABLED=FALSE`、`SKILLS_ENABLED=FALSE`、`DEEPAGENT_SUBAGENT_ENABLED=FALSE`、`LONG_TERM_MEMORY_ENABLED=FALSE`。
2. 启用 `SKILLS_ENABLED=TRUE`，验证技能读取与 `/skills/` 只读防护。
3. 启用 ZenKB：完成迁移、配置 token 与集合、`ZENKB_ENABLED=TRUE`；再启用 `DEEPAGENT_SUBAGENT_ENABLED=TRUE`（可选 `LLM_RESEARCH_MODEL`），验证调研进度事件、ZenKB 指标、引用与验签。
4. 最后启用 `LONG_TERM_MEMORY_ENABLED=TRUE`，验证跨 Thread 共享同空间/同用户记忆、跨空间或跨用户隔离。

**一键回滚**：将 `.env` 中 `ZENKB_ENABLED`、`SKILLS_ENABLED`、`DEEPAGENT_SUBAGENT_ENABLED`、`LONG_TERM_MEMORY_ENABLED` 全部改为 `FALSE` 并重启后端。所有 M4 路由与建表初始化受开关保护，降级无需改动数据库结构；已写入的长期记忆数据保留但不暴露。仅关闭 ZenKB 时将 `ZENKB_ENABLED=FALSE` 即可，其工具、提示和子代理委派会被动态隐藏。

## M5 双模式与离线迁移

同一份代码支持 `APP_PROFILE=local`（SQLite 文件库）与 `APP_PROFILE=server`
（PostgreSQL + pgvector）。两套示例配置：`.env.local.example`、
`.env.server.example`；`deploy/local/` 与 `deploy/server/` 提供启动入口，
不覆盖既有 `.env`。

### 迁移命令（源库只读）

```powershell
# 在 ty_backend 目录，源库信息只放进隔离环境
$env:M5_SOURCE_URL = "postgresql+asyncpg://<user>:<pass>@127.0.0.1:5433/taiyi"
$env:M5_SOURCE_FILES = "D:\taiyi-files"
$env:M5_SOURCE_EXPORT_DIR = "D:\taiyi-files\exports"   # 可选，默认 <FILES>\exports

python -m scripts.m5 copy --dry-run --target D:\m5\local --report D:\m5\preflight.json
python -m scripts.m5 copy --target D:\m5\local --report D:\m5\copy.json
python -m scripts.m5 verify --target D:\m5\local --report D:\m5\verify.json

# 备份与恢复（先停 API/Worker/Beat）
python -m scripts.m5 backup --source D:\m5\local --target D:\m5\backup --report D:\m5\backup.json
python -m scripts.m5 restore --source D:\m5\backup --target E:\m5\restored --report D:\m5\restore.json
```

退出码：`0` 通过；`1` 数据或前置条件不符（版本、未知表、未结任务、缺失持久
文件、启用长期记忆但无导出器、目标非空、核验失败、备份被篡改）；`2` 参数或
运行错误。预检报告只含计数、标识与摘要，不含连接串、令牌、正文或文件内容。

规则：

- 写入只发生在目标同盘暂存目录，核验通过后才改名为 `--target`；失败保留带
  `.m5-staging` 标记的隔离现场，已有目标一律拒绝覆盖。
- 复制不包含向量、LangGraph Saver、队列与派生索引；Local 侧执行
  `search_index rebuild --all` 重建 FTS。`podcasts.file_location` 等路径按新
  文件根改写，`book_jobs.artifact_path` 保持相对路径。
- `M5_SOURCE_MEMORY=1` 或源库 `store` 表非空时阻断复制：当前没有长期记忆
  导出器，禁止跨用户合并。
- 备份目录默认可放在 `D:\m5\backup`；`.gitignore` 已排除 `ty_backend/data/`、
  `deploy/*/data/` 与 `.m5-backups/`。回切原 PG 只恢复原配置与队列，Local 新增
  内容不会自动回流。

### 两套启动入口

```powershell
# 以下命令在仓库根目录执行（本文件的上一级）
cd ..

# Local：只起 Redis，再启动 API/Worker/Beat
powershell -File deploy/local/start.ps1 -ApiPort 8101

# Server：先校验 Compose，再启动
docker compose -p m5-server --env-file ty_backend/.env.server `
  -f deploy/server/compose.yml config --quiet
docker compose -p m5-server --env-file ty_backend/.env.server `
  -f deploy/server/compose.yml up -d --build
```

## 关键环境变量

| 变量 | 说明 |
| --- | --- |
| `DATABASE_URL` | PostgreSQL 连接串（需 pgvector） |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | Celery broker / result backend（Redis） |
| `SECRET_KEY` | 应用密钥 |
| `AUTH_TYPE` | `GOOGLE` 或非 Google（`JWT`/`LOCAL`） |
| `LLM_MODEL` / `LLM_API_KEY` / `LLM_BASE_URL` | 主对话模型（OpenAI 兼容或 Anthropic 路由） |
| `LLM_TEMPERATURE` / `LLM_CONTEXT_WINDOW` | 主模型温度与上下文窗口 |
| `EMBEDDING_MODEL` | 向量模型，维度需与 pgvector 匹配 |
| `ZENKB_*` | ZenKB 方案 A 配置，见上 |
| `DEV_AUTO_USER` 等 | 本地开发自动用户/token，可写前端 `.env.local` |
| `UVICORN_HOST` / `UVICORN_PORT` | 服务监听配置 |

## 开发与质量

```powershell
# 在 ty_backend 目录
uv run pytest -v
uv run ruff check .
uv run ruff format --check app tests
```

当前测试覆盖 M1（上下文/运行时隔离）、M2（ZenKB/SSE 引用）、M3（流式可观测性与可恢复续接）、M4（子代理 + 进度桥接、只读 Skills、长期记忆隔离、安全红线与 Prompt 瘦身）。`tests/integration/test_m4_deepagent_e2e.py` 完全不依赖外部 LLM/数据库，使用 Fake Chat Model、`MemorySaver`、`InMemoryStore` 与 Mock ZenKB 客户端完成验收。

## 相关文档

- 根目录 `README.md`：项目总览、灰度与回滚。
- `docs/plans/2026-12-22-v0.2.0-m4-implementation-plan.md`：M4 实施计划。
- `AGENTS.md`：仓库开发约定。
