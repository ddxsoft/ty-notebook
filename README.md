# Ty Notebook

Taiyi Notebook 是一个基于 FastAPI、Next.js 与 DeepAgents/LangGraph 的个人知识库问答与研究工作台。当前封版版本：**v0.3.0**。

## v0.3.0 变更说明

v0.3.0 完成阅读研学闭环与正式封版（M4）：

- **精准溯源定位**：新增 `resolve_reader_position`，按 `chunk_id` → 本地 Chunk 文本 → 行号区间 → 页码区间（同页以 `quote` 决胜）→ 章节页码回退 → 全文引文匹配的顺序定位到章节与段落。`CitationDrawer` 新增「在阅读器中打开并定位」，以新标签页保护首页正在进行的 SSE 对话；目标段落在阅读器中自动滚动并暖琥珀高亮。
- **ZenKB 修订同步与无损继承**：阅读目录对 ZenKB 3.2 文档非阻塞探测新修订（可缓存的过期结果 30s 内不重复请求上游；离线与 Contract 3.1 自动降级）。`POST /api/v1/reader/items/{id}/sync` 在单一事务内重建章节，按 `content_hash` 继承未修改段落的机器译文、人工校对与锁标志，并按 `(chapter_key, content_hash)` 重映射阅读进度与书签；修改段等待重新翻译，失败完整回滚。
- **右侧三合一 `ReaderCompanionDrawer`**：默认折叠，桌面为 `w-[360px]` 侧栏，`<1280px` 为带遮罩的滑出抽屉。集成 `AI 伴读`（复用 `useTaiyiChat`、伴读线程、引文预览与快捷提示，流式回答中的引用可继续验签）、`阅读笔记`（自动匹配/新建「阅读笔记 · 书名」，一键摘录双语引用块并立即落盘，与首页 `NotesPanel` 互通）、`术语与任务`（本书专属/空间全局术语管理，活跃与最近预翻译任务进度及取消）。
- **全模式段落工具条**：`BilingualBlockRow` 在原文、双语、公式与代码块中均可使用「问 AI / 摘录到笔记 / 复制」；仅双语已译态展示「重译（标准/学术/直译）」与「校对编辑」。
- **验收与收口**：新增定位、修订同步、前端伴读与 v0.3.0 端到端集成测试；前后端版本升至 `0.3.0`，M4 不新增数据库迁移。

### v0.2.0 历史归档（简要）

v0.2.0 在 DeepAgents M4 底座上完成运行时升级（DeepAgents `>=0.7.0`、LangGraph 1.x、LangChain 1.x）、PostgreSQL 连接池化 Checkpointer、`zenkb_researcher` 研究子代理与实时调研进度、只读 Skills 渐进式披露、跨会话长期记忆命名空间隔离，以及离线验收与回滚说明。

## 高级功能开关

以下变量示例见 `ty_backend/.env.example`。修改 `.env` 后重启后端生效。

### 阅读器与多后端翻译

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `READER_ENABLED` | `TRUE` | `/api/v1/reader/*` 总开关（包括翻译路由）；设为 `FALSE` 全部返回 `503`，退回 v0.2.0 工作台且历史阅读、译文、进度数据保留。 |
| `READER_MAX_UPLOAD_MB` | `100` | 阅读器上传文件大小上限（MB，配置为 1..500）。 |
| `READER_ASYNC_PARSE_THRESHOLD_BYTES` | `5242880` | 超过此字节数的大文件改由 Celery 异步解析（默认 5 MiB）。 |
| `TRANSLATION_ENABLED` | `TRUE` | 独立翻译引擎开关；设为 `FALSE` 后退回纯阅读器，`/translate-stream`、`/translate-jobs` 等翻译动作返回 `503`，`/reader/items`、`/toc`、`/chapters/{id}/blocks` 仍为 `200`，缓存与人工校对保留。 |
| `TRANSLATION_PROVIDER` | `openai_compatible` | 翻译后端：`openai_compatible`（Ollama / vLLM / llama.cpp / 云端 OpenAI 兼容接口）、`deepl` 或 `anthropic`。 |
| `LLM_TRANSLATION_MODEL` | 空 | 翻译专用模型；留空时回退 `LLM_MODEL`（Anthropic 兼容其模型默认值）。 |
| `TRANSLATION_BASE_URL` | 空 | 翻译专用 endpoint；留空时回退 `LLM_BASE_URL`。本地 Ollama 示例：`http://127.0.0.1:11434/v1`。 |
| `TRANSLATION_API_KEY` | 空 | 翻译专用密钥；留空时回退 `LLM_API_KEY`。本地 Ollama 可填 `ollama`。 |
| `TRANSLATION_TEMPERATURE` | `0.1` | 翻译采样温度。 |
| `DEEPL_API_KEY` | 空 | DeepL 密钥；以 `:fx` 结尾时使用免费端点，否则使用付费端点。 |
| `DEEPL_API_URL` | 空 | 可选的 DeepL 完整 endpoint 覆盖，例如 `https://api-free.deepl.com/v2/translate`。 |
| `TRANSLATION_MAX_CONCURRENCY` | `3` | 后台预翻译并发上限（1..10）。 |
| `TRANSLATION_BATCH_MAX_BLOCKS` | `8` | 单次视口流式翻译 SSE 请求可包含的最大段落数（1..20）。 |

本机 Ollama 与 DeepL 的 `.env.example` 示例：

```dotenv
# 本地 Ollama（OpenAI 兼容）
TRANSLATION_PROVIDER=openai_compatible
LLM_TRANSLATION_MODEL=qwen2.5:14b
TRANSLATION_BASE_URL=http://127.0.0.1:11434/v1
TRANSLATION_API_KEY=ollama

# 或 DeepL（免费版密钥以 :fx 结尾）
TRANSLATION_PROVIDER=deepl
DEEPL_API_KEY=your-deepl-key:fx
DEEPL_API_URL=https://api-free.deepl.com/v2/translate
```

翻译时公式、行内公式、代码与链接目标由占位符保护；术语表在后续翻译与单段重译中自动注入，本书专属术语覆盖空间全局术语；人工校对段落以 `is_user_edited` 锁定。

### ZenKB 与 DeepAgent

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ZENKB_ENABLED` | `FALSE` | ZenKB 只读集成总开关。 |
| `ZENKB_BASE_URL` / `ZENKB_API_TOKEN` | 空 | ZenKB 服务地址与 Consumer Token；生产环境使用 HTTPS。 |
| `ZENKB_COLLECTION_IDS` | 空 | 可选全局默认集合白名单（逗号分隔 UUID）；空间绑定为 `NULL` 且此项为空时使用全部已授权活跃集合。 |
| `DEEPAGENT_SUBAGENT_ENABLED` | `TRUE` | 注册专用 `zenkb_researcher` 子代理；设为 `FALSE` 后不再注册该子代理。ZenKB 未授权给当前空间时会隐藏委派任务并过滤其工具。 |
| `LLM_RESEARCH_MODEL` | 空 | 研究子代理专用模型名；留空时复用主 `LLM_MODEL`。 |
| `LLM_RESEARCH_TEMPERATURE` | `0.1` | 研究子代理采样温度。 |
| `SKILLS_ENABLED` | `TRUE` | 将只读技能挂载到 `/skills/` 并启用渐进式披露。 |
| `LONG_TERM_MEMORY_ENABLED` | `FALSE` | 启用 `/memories/` 跨会话长期记忆和独立 `AsyncPostgresStore` 连接池。 |
| `STORE_POOL_MAX_SIZE` | `5` | 长期记忆独立连接池的最大连接数。 |

## ZenKB 方案 A 接入步骤

ZenKB 以**只读 REST 客户端**方式接入，启用前请确认 ZenKB 服务可访问并具备 Consumer Contract 3.x 能力。v0.3.0 在 Contract 3.2 下提供双源书库与修订探测；连接旧版 3.1 时自动隐藏列表能力并保持引用直达阅读，不阻塞既有本地资料与对话。

1. **执行数据库迁移**（写入空间级 ZenKB 集合绑定字段与阅读/翻译表）：

   ```powershell
   cd ty_backend
   uv run alembic upgrade head
   ```

2. **配置后端 `.env`**：

   ```dotenv
   ZENKB_ENABLED=TRUE
   ZENKB_BASE_URL=http://127.0.0.1:8768
   ZENKB_API_TOKEN=<consumer-token>
   # 可选：全局默认集合白名单（逗号分隔 UUID）；留空表示继承所有已授权活跃集合
   ZENKB_COLLECTION_IDS=
   ZENKB_SEARCH_DEADLINE_MS=12000
   ZENKB_ALLOW_DEGRADED=TRUE
   ```

3. **空间级集合配置为三态**（`search_spaces.zenkb_collection_ids`）：
   - `NULL`：继承全局规则；若 `ZENKB_COLLECTION_IDS` 也为空，则允许全部已授权且活跃的集合。
   - `[]`（显式空列表）：该 SearchSpace 禁用 ZenKB。
   - `["<collection-uuid>", ...]`：仅允许与全局授权/活跃集合的交集，过期或越权 ID 会被过滤，工具请求越界集合、阅读器同步越界集合均会被拒绝。

4. **启动后端与前端**，在对话中观察 `data-zenkb-metrics`、`data-citation-map`、`data-subagent-status` 事件，以及回答中的 `[citation:zk-N]` 可点击校验引用。阅读器打开 ZenKB 文档后可查看目录、双语翻译，源文档发布新修订时顶部会出现琥珀色「同步最新修订」提示。

ZenKB 不可用或契约不兼容时客户端会降级；可设置 `ZENKB_ENABLED=FALSE` 完全关闭该能力。

## 灰度发布与回滚

### 数据库迁移

上线 v0.3.0 前先在后端目录执行：

```powershell
cd ty_backend
uv run alembic upgrade head
```

阅读域 7 张表及翻译/术语/任务表由迁移 `c8d9e0f1a2b3`（`add_reader_and_translation_tables`，接在 `b7c8d9e0f1a2` 之后）创建。M4 的定位引擎、修订同步与伴读抽屉**零新增迁移**，回滚无需降级数据库，历史数据不会因关闭开关而被删除。

### 分阶段灰度（每次修改 `.env` 后重启后端）

1. **迁移后基线**：关闭新能力，确认既有工作台正常：

   ```dotenv
   READER_ENABLED=FALSE
   TRANSLATION_ENABLED=FALSE
   ZENKB_ENABLED=FALSE
   SKILLS_ENABLED=FALSE
   DEEPAGENT_SUBAGENT_ENABLED=FALSE
   LONG_TERM_MEMORY_ENABLED=FALSE
   ```

2. **第一级：纯阅读器灰度**：设置 `READER_ENABLED=TRUE`、`TRANSLATION_ENABLED=FALSE`；按需开启 `ZENKB_ENABLED=TRUE` 并配置空间集合。验证双源书库、多格式导入与解析、目录、正文、书签/进度、原文模式「问 AI / 摘录到笔记 / 复制」以及 `/reader/items`、`/toc`、`/blocks` 均正常，翻译入口不执行写操作。
3. **第二级：翻译引擎灰度**：先配置 `TRANSLATION_PROVIDER` 及对应模型/密钥（本地 Ollama 或 DeepL 示例见上），再设置 `TRANSLATION_ENABLED=TRUE`。验证视口流式双语对照、人工校对锁定、术语表生效、伴读抽屉预翻译任务，以及 ZenKB 修订同步后的译文延续。
4. **进阶功能**：按需开启 `SKILLS_ENABLED=TRUE`、`DEEPAGENT_SUBAGENT_ENABLED=TRUE`、`LONG_TERM_MEMORY_ENABLED=TRUE`，分别验证技能只读防护、多跳调研引用和长期记忆隔离。

### 两级平滑降级 / 一键回滚

- **一级回滚（退回纯阅读器）**：设置 `TRANSLATION_ENABLED=FALSE` 并重启。`/translate-stream`、`/translate-jobs` 等翻译动作返回 `503`，阅读器书库、目录、正文与阅读笔记仍可用；已保存的译文、人工校对、术语与任务记录保留，待重新开启后继续使用。
- **二级回滚（退回 v0.2.0 工作台）**：设置 `READER_ENABLED=FALSE` 并重启。全部 `/api/v1/reader/*`（包括翻译子路由）返回 `503`；`/api/v1/zenkb/status` 与对话内置 ZenKB 能力仍正常，历史阅读数据完整保留。若需同时停用 ZenKB，再设置 `ZENKB_ENABLED=FALSE`。
- **完整一键回滚**：将开关恢复为基线值并重启即可平滑降级，无需回滚数据库迁移，无需删除任何阅读、翻译或术语数据。

## 本地启动

### 后端

```powershell
cd ty_backend
# 依赖见 ty_backend/README.md；需要 PostgreSQL(pgvector)、Redis 与 FFmpeg
uv run alembic upgrade head
uv run python main.py --reload
```

Celery worker / beat（需要 Redis；后台预翻译任务依赖 worker）：

```powershell
uv run celery -A app.celery_app worker --loglevel=info
uv run celery -A app.celery_app beat --loglevel=info
```

### 前端

```powershell
cd ty_web
npm run dev
```

前端默认运行于端口 8080，通过 `/api/backend/*` rewrite 代理到 `http://localhost:8000/api/v1/*`。

## 自动化验收命令

后端（`ty_backend` 目录）：

```powershell
uv run alembic upgrade head
uv run pytest -v
uv run ruff check .
uv run ruff format --check app tests
```

前端（`ty_web` 目录）：

```powershell
npx tsc --noEmit
npm run lint
npm run build
```

v0.3.0 重点验收入口：

- 后端定位与同步单测：`tests/unit/test_reader_locator.py`、`tests/unit/test_reader_sync.py`。
- 后端端到端集成：`tests/integration/test_reader_v030_e2e.py`（定位 + 翻译 + 术语 + 人工校对 + 修订同步、本地 Chunk 与进度、两级开关降级、跨空间 RBAC/集合隔离）。

## 其他环境说明

- 前后端 API 前缀统一为 `/api/v1`，前端通过 Next.js rewrite 代理。
- Dev 自动用户可通过 `DEV_AUTO_USER` 等变量启用；生成 token 并写入 `.dev-token`，可选写入 `ty_web/.env.local` 的 `NEXT_PUBLIC_AUTH_TOKEN`。
- OpenAI 兼容 embedding 参数：`OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_EMBEDDING_TOKENIZER`、`OPENAI_EMBEDDING_DIMENSION`、`OPENAI_EMBEDDING_MAX_TOKENS`。
- CodeChunker 缺可选依赖时自动回退到 `RecursiveChunker`。
- 历史 Alembic 迁移归档在 `ty_backend/alembic/versions_legacy`，当前基线为 `ty_backend/alembic/versions/86ef51dfe776_init.py`。
- 前端需配置 `NEXT_PUBLIC_AUTH_TOKEN` 或 localStorage 中的 `auth_token`。
