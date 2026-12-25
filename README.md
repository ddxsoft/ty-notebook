# Ty Notebook

Taiyi Notebook 是一个基于 FastAPI、Next.js 与 DeepAgents/LangGraph 的个人知识库问答与研究工作台。当前版本：**v0.8.0「桌面发行版」**（提供跨平台纯 Rust 无窗口桌面启动器 + 系统托盘、轻量核心桌面安装包/便携包、云端 OpenAI 兼容 TTS + 无 FFmpeg WAV 无损拼接与按需 FFmpeg 管理、系统 Edge/Chrome 离线 PDF 导出，同时保持 Local CLI 与 Server PG16/Redis/Celery 双模完全同源）。

## v0.8.0 变更说明

- **轻量核心桌面分发（M1–M4）**：将 ~2.3 GB 重型本地 ML 与 Server 专属依赖拆入 `[project.optional-dependencies]`（`server`、`ml`、`docx`、`all`），推出纯 Rust 无窗口桌面启动器与系统托盘（`desktop/launcher`，Windows Release 仅 ~0.8 MB 零黑窗），内置单实例复用、Win32 Job Object 防孤儿进程、安装/便携（`portable.flag`）彻底隔离、旧库先备份校验后升级以及托盘「从备份恢复…」。桌面使用与打包说明见 [desktop/README.md](desktop/README.md)。
- **离线 PDF 浏览器复用与云端 TTS / 按需 FFmpeg**：离线 PDF 导出自动复用系统 Edge/Chrome/Chromium；播客支持 OpenAI 兼容云端 TTS（加密保存 `TTS_API_KEY`），无 FFmpeg 时自动无损拼接 WAV，可在 Web「设置 → 运行与维护」或播客页一键下载/移除托管 FFmpeg。
- **双模同源零迁移**：SQLite 保持 `0006_reader_annotations`，PostgreSQL 保持 `f1a2b3c4d5e6`，Local 桌面版、Local CLI 脚本与 Server 模式共用同一代码库与 `0.8.0` 版本号。验收记录见 `docs/verification/2026-12-25-v0.8.0-m4.md`。

### v0.7.0 变更说明（历史归档）

v0.7.0「研著贯通版」在 v0.6.1 轻舟顺手版基础上，原生兼顾非虚构/学术/技术与长篇小说双模创作，仅新增 1 次双端同步可逆迁移、零新增运行时依赖，Local 与 Server 100% 同步受益：

- **阅读高亮批注与修订继承（M1）**：新增 `reader_annotations` 表（SQLite `0006_reader_annotations` / PG `f1a2b3c4d5e6`），支持原文与译文侧段落/划词高亮、标签与 8 类双模分类；`/reader/[itemId]` 提供行内批注与伴读抽屉批注卡片，`/reader` 书库新增「批注卡片」跨书视图，写作台支持一键从阅读批注导入素材。修订同步按 `(content_hash, occurrence_index)` 无损重绑，消失块转为 `is_orphaned=true` 零丢失。
- **DeepAgent 阅读库工具与 Chat → Book 闭环（M2）**：升级 `CitationRegistry` 支持 `zk-N` / `rd-N` 多前缀独立计数，新增只读工具 `search_reader_library` 与 `read_reader_blocks`（受 `READER_ENABLED` 控制）。`MarkdownViewer` 与 `CitationDrawer` 统一验签临时句柄与书稿持久键（`rd-{block_id}` / `ra-{annotation_id}` / `zk-{8hex}`）并直达目标段落。首页对话消息支持「转入书稿」三路径（存素材、生成防碰撞草稿章、两步 AI 大纲预览 + 严格 HITL `mode="append"` 嵌套追加提案）。
- **双模真相库可视化、实时引用体检与导出模板（M3）**：全 10 类实体通用支持关系边与时间轴字段，新增 `GET /books/{id}/bible/graph` 与 `/bible/timeline` 及零新依赖的原生 SVG 关系图与双轴时间轴；新增 `GET /books/{id}/citations/audit` 与 `PUT /books/{id}/sources/{source_id}`，在写作台提供引用体检面板与素材定位就地修复；新增 5 套离线安全导出模板（`classic_book` / `academic_monograph` / `technical_manual` / `warm_fiction` / `minimal_report`），支持 `Book.cover_config["export_preset"]` 持久化并严格阻断原始 CSS 注入与外链。
- **升级迁移与回退说明（M4）**：升级前须完整备份业务库与附件；SQLite 从 `0005_local_owner` 显式升级至 `0006_reader_annotations`（`migrate upgrade --require-profile local --backup-dir ...`），PG 从 `e0f1a2b3c4d5` 升级至 `f1a2b3c4d5e6`（`alembic upgrade head`）。`scripts/m5_transfer.py` 已兼容旧版缺少 `reader_annotations` 的快照备份与校验。回退须同时使用匹配的旧程序与升级前备份快照。验收记录见 `docs/verification/2026-12-25-v0.7.0-m4.md`。

### v0.6.1 变更说明（历史归档）

v0.6.1「轻舟顺手版」在 v0.6.0 零中间件底座上，把日常高频配置、任务观测与基础维护全部收口到 Web 界面，保持零新增数据库迁移与零新增运行时依赖：

- **Web 配置中心（M1，Local 可写热生效 / Server 只读裁剪）**：Local 新增受保护覆盖文件 `<DataDir>/local-settings.json`（与 `local-secret.key` 同级，密钥经 `SECRET_KEY` 派生 Fernet 加密，**不进入业务库备份**），支持三态覆盖（`values` 覆盖/回落基底、`unset` 显式置空、敏感字段加密更新/清除/置空）与 `LLM_PROVIDER` 显式切换。保存后 API 原地刷新并清理 Agent/ZenKB/Memory 缓存，独立进程 `local_runner` 在任务前按 `revision` 自动同步，无需重启；新增 `POST /api/v1/local/settings/test` 10 秒超时连通性探测。Server 模式不挂载写接口（返回 `404`），`GET /api/v1/system/settings` 对 Server 全用户及 Local 非所有者严格裁剪内网 URL 与脱敏密钥片段。
- **统一任务中心（M2，双模式共用）**：新增 `GET /api/v1/tasks` 聚合文档导入、索引重建、阅读解析、翻译、写作与播客 6 类任务（严格按空间与域 RBAC 过滤）；Local 叠加 `local_executions` 串行队列位次与 `pending_reconcile` 摘要。顶栏新增带琥珀色提醒徽标与按需轮询的 `TaskCenterDrawer`，支持取消、二次确认付费重试以及 `POST /api/v1/tasks/{domain}/{ref_id}/dismiss` 核对放弃（释放 `local_podcast_slot` 槽位）；保留运行中付费播客取消转 `pending_reconcile` 的安全不变量。
- **可视化维护、运维脚本与离线字体构建（M3）**：设置弹窗升级为三 Tab 控制台（工作区 / 模型与开关 / 运行与维护），新增 `GET /api/v1/system/runtime`、FTS 索引检查/重建以及 `m5` 兼容的在线安全备份/校验/删除接口（通过跨进程 `_maintenance_lock` 与 API 文件写围栏防止竞态，运行中任务返回 `409`）。新增 `deploy/local/backup.ps1` 与 `deploy/local/restore.ps1` 一键脚本（恢复绝不覆盖原目录并自动冻结未决付费任务）。移除 `ty_web/app/layout.tsx` 对 Google Fonts 的构建期外网依赖，支持断网 `npm run build`。
- **双模式与零迁移兼容（M4）**：SQLite 维持 `0005_local_owner`，PostgreSQL 维持 `e0f1a2b3c4d5`；验收记录见 `docs/verification/2026-12-25-v0.6.1-m4.md`。

### v0.6.0 变更说明（历史归档）

v0.6.0「轻舟版」在 v0.5.0 双模式架构（Local / Server）基础上，实现 Local 零中间件一键启动与免手动登录：

- **本地串行后台任务（M1）**：新增 SQLite 持久执行表 `local_executions`（迁移头 `0005_local_owner`）与单进程串行执行器 `python -m app.infrastructure.tasks.local_runner`；复用六类任务业务处理器（文档导入、索引重建、阅读解析、翻译、写作/出版、播客），移除 Local 对 Redis、Celery Worker 与 Beat 的运行依赖。付费外部调用记录意图与回执，中断或恢复快照后转为 `pending_reconcile`，禁止自动重发。
- **本地身份与能力发现（M2）**：新库自动在事务内创建本地所有者与默认空间，旧库无绑定时返回 `owner_confirmation_required` 要求原身份确认（不自动接管首个用户）。启动器通过短时单次票据（`POST /api/v1/local/session/exchange`）换取实例绑定 JWT，Server 模式禁用该入口（404）。新增 `GET /api/v1/system/capabilities` 控制导航与功能可见性，并在翻译、写作、播客原页面提供重复计费风险确认重试。
- **一键启停与升级恢复（M3）**：提供 `deploy/local/start.ps1` 与 `deploy/local/stop.ps1` 以及辅助 CLI `app.infrastructure.local_launcher`（`prepare`、`issue-ticket`、`freeze-restored`、`pending-summary`）；支持重复启动复用当前实例、脏目录/缺配对文件/端口冲突拦截。`scripts/m5.py` 支持旧版（`0003_search`）升级前备份与未决盘点，恢复快照核验后自动持锁冻结未决付费任务为 `pending_reconcile`。
- **双模式兼容**：Server 模式保持原有登录、权限、PostgreSQL（pgvector）、Redis 与 Celery 协议；详情见 `deploy/local/README.md` 与 `deploy/server/README.md`。

### v0.4.0 变更说明（历史归档）

v0.4.0 完成书籍写作工作台（M1–M4）与正式封版：

- **创作基座（M1）**：书架、书籍元数据、多级大纲（卷/章/节/附录）、Markdown 正文、版本冲突检测与自动/手动快照，`book_jobs.artifact_path` 等字段由迁移 `e0f1a2b3c4d5` 一次建好。
- **真相库与文风（M2）**：双模实体库（非虚构 5 类 / 小说 5 类）、本书覆盖空间的两级术语表、文风指南、划词 Inline Diff 与 AI 伴写抽屉。
- **素材、提案与一致性（M3）**：阅读器/ZenKB/本地资料跨模块入素材箱，HITL 待审提案审批，规则 + LLM 一致性体检，Celery 后台任务与阶段进度。
- **出版编译（M4）**：新增 `CompiledBook` 预编译流水线（占位符保护的中英排版、章节编号、状态过滤、双源引用去重与 BibTeX），以及 Markdown/Quarto ZIP、EPUB3、离线 KaTeX 印刷级 PDF、可选 DOCX 四种导出器。PDF 由 Celery 异步渲染，Playwright 路由层拒绝一切 `http(s)` 外链，断网也能排版公式；下载接口先鉴权再 `resolve_safe_export_path` 校验，杜绝目录穿越与跨书/跨空间访问。
- **阅读器一键回灌（M4）**：`POST /books/{id}/publish-to-reader` 将 `CompiledBook` 映射为 `ParsedBook`，首次创建 `ReaderItem(source_type="book_draft")`，后续复用 v0.3.0 `sync_reader_item_revision()`，按段落 `content_hash` 无损继承双语译文、人工校对与阅读进度。
- **前端三合一右栏**：`AI 伴写` | `审校与提案` | `版本与导出` 三个 Tab；导出抽屉支持多格式勾选、纸张尺寸/引用样式/导出前快照等高级选项、近期产物进度与 Bearer 鉴权 Blob 下载，以及阅读器回灌预览与 `/reader/[id]` 直达。
- **验收与收口**：前后端版本升至 `0.4.0`；M4 零新增数据库迁移，回滚无需降级数据库。

### v0.3.0 历史归档（简要）

v0.3.0 完成阅读研学闭环：`resolve_reader_position` 精准溯源定位、ZenKB 3.2 修订同步与译文/进度无损继承、右侧三合一 `ReaderCompanionDrawer`（AI 伴读 / 阅读笔记 / 术语与任务）以及全模式段落工具条；前后端版本 `0.3.0`，零新增迁移。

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

### 书籍写作与导出（v0.4.0）

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WRITING_ENABLED` | `TRUE` | `/api/v1/books/*` 总开关；设为 `FALSE` 后全部写作接口返回 `503`，仅 `/api/v1/books/status` 仍返回 `200` 且 `enabled=false`，历史书稿零丢失。 |
| `WRITING_AI_ENABLED` | `TRUE` | AI 伴写、划词改写、起草/一致性/真相库后台任务开关；设为 `FALSE` 后这些动作返回 `503`，手工写作、快照、素材、真相库 CRUD、提案审批与导出仍可用。 |
| `WRITING_EXPORT_ENABLED` | `TRUE` | 导出任务与下载开关；设为 `FALSE` 后 `export_book` 任务与下载接口返回 `503`，写作、AI 与「发布到阅读器」不受影响。 |
| `LLM_WRITING_MODEL` | 空 | 写作专用模型名；留空时回退 `LLM_MODEL`。 |
| `WRITING_BASE_URL` / `WRITING_API_KEY` | 空 | 写作专用 endpoint / 密钥；留空时回退 `LLM_BASE_URL` / `LLM_API_KEY`。 |
| `WRITING_TEMPERATURE` | `0.4` | 写作采样温度。 |
| `WRITING_EXPORT_DIR` | `ty_backend/books_exports` | 导出产物根目录，产物按 `{space_id}/{book_id}/` 隔离存放。 |
| `WRITING_MAX_SNAPSHOTS_PER_CHAPTER` | `50` | 每章自动/手动快照保留上限（10..500）。 |
| `WRITING_KATEX_CSS_PATH` | 空 | 可选：自定义本地 KaTeX CSS 路径；留空时自动探测 `ty_web/node_modules/katex/dist/katex.min.css`，缺失则以清晰数学排版降级渲染。 |

导出产物由 Celery worker 生成：Markdown/Quarto ZIP 含 `_quarto.yml`、`references.bib`、分章 `.md` 与 `bible/` 真相库备份；EPUB3 内嵌暖纸本 CSS 与多级目录；PDF 强制离线渲染并拒绝任意外链（防 SSRF）；`python-docx` 未安装时 `docx` 自动从可用格式中移除并给出清晰降级提示。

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

上线 v0.4.0 前先在后端目录执行：

```powershell
cd ty_backend
uv run alembic upgrade head
```

阅读域 7 张表及翻译/术语/任务表由迁移 `c8d9e0f1a2b3`（`add_reader_and_translation_tables`，接在 `b7c8d9e0f1a2` 之后）创建；写作域 `books`、`book_chapters`、`book_jobs`、`book_entities`、`book_chapter_sources` 等表由迁移 `e0f1a2b3c4d5`（`add_book_writing_tables`，当前 head）创建。v0.4.0 M4 的导出与阅读器回灌**零新增迁移**，`books.linked_reader_item_id` 与 `book_jobs.artifact_path` 已在该迁移中就绪；回滚无需降级数据库，历史数据不会因关闭开关而被删除。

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

### v0.4.0 书籍写作三级灰度 / 一键回滚

每次修改 `.env` 后重启后端（Celery worker 需同时重启以加载新开关）：

1. **第一级（导出）**：设置 `WRITING_EXPORT_ENABLED=FALSE`。`export_book` 任务与下载返回 `503`，书架、写作、AI 伴写、快照与「发布到阅读器」保持可用。
2. **第二级（AI）**：再设置 `WRITING_AI_ENABLED=FALSE`。AI 起草、划词、一致性/真相库后台任务返回 `503`；手工写作、快照、素材箱、真相库 CRUD、提案审批与导出（若开启）保持 `200`。
3. **第三级（写作台）**：再设置 `WRITING_ENABLED=FALSE`。全部 `/api/v1/books/*` 返回 `503`，仅 `/api/v1/books/status` 返回 `200` 且 `enabled=false`；首页问答、ZenKB 与阅读器全流程零影响。
4. **一键回滚**：将 `WRITING_ENABLED`、`WRITING_AI_ENABLED`、`WRITING_EXPORT_ENABLED` 恢复为 `TRUE` 并重启即可，无需回滚迁移或清理导出目录；`READER_ENABLED=FALSE` 时「发布到阅读器」返回 `503`，其余写作能力不受影响。

## 本地启动

### Local 模式（v0.6.1 轻舟顺手版，推荐个人使用）

无需 Docker、PostgreSQL、Redis、Celery Worker 或 Beat；准备 Python 3.12（`ty_backend/.venv`）与 Node.js 并在 `ty_web/` 完成一次 `npm run build`（支持断网构建）后，建议使用 PowerShell 7（`pwsh`）运行：

```powershell
# 一键启动（API + 本地任务执行器 + Web），就绪后自动打开浏览器
pwsh -File deploy/local/start.ps1

# 停止当前实例（先停 Web/API，再优雅停止执行器）
pwsh -File deploy/local/stop.ps1

# 离线安全备份与恢复（恢复只写入全新目录，不覆盖原目录）
pwsh -File deploy/local/backup.ps1
pwsh -File deploy/local/restore.ps1 -BackupDir "<备份目录>"
```

配置模板见 `ty_backend/.env.local.example`；日常模型/密钥/开关配置与在线备份可直接通过 Web 设置面板操作。旧库升级、快照备份恢复与回退（**快照后的修改不会自动合并**）说明见 `deploy/local/README.md`。

### Server 模式（开发/多用户部署）

部署模板见 `deploy/server/README.md` 与 `ty_backend/.env.server.example`。

#### 后端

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
npm run test
npx tsc --noEmit
npm run lint
npm run build
```

v0.4.0 重点验收入口：

- 后端预编译与导出单测：`tests/unit/test_writing_exporter_preprocess.py`、`tests/unit/test_writing_exporters_md_epub.py`、`tests/unit/test_writing_exporters_pdf_docx.py`。
- 后端导出与阅读器回灌集成：`tests/integration/test_writing_export_and_reader_publish.py`（开关分离、异步导出、鉴权下载、跨空间 RBAC、发布/重发布译文继承）。
- 后端 v0.4.0 全链路：`tests/integration/test_writing_v040_e2e.py`（M1–M4 全闭环 + 三级开关降级矩阵）。
- 前端导出抽屉：`tests/books-export-and-publish.test.tsx`（多格式编译、鉴权 Blob 下载、docx 降级、阅读器回灌、导出开关降级）。

v0.3.0 验收入口（历史）：

- 后端定位与同步单测：`tests/unit/test_reader_locator.py`、`tests/unit/test_reader_sync.py`。
- 后端端到端集成：`tests/integration/test_reader_v030_e2e.py`（定位 + 翻译 + 术语 + 人工校对 + 修订同步、本地 Chunk 与进度、两级开关降级、跨空间 RBAC/集合隔离）。

## 其他环境说明

- 前后端 API 前缀统一为 `/api/v1`，前端通过 Next.js rewrite 代理。
- Dev 自动用户可通过 `DEV_AUTO_USER` 等变量启用；生成 token 并写入 `.dev-token`，可选写入 `ty_web/.env.local` 的 `NEXT_PUBLIC_AUTH_TOKEN`。
- OpenAI 兼容 embedding 参数：`OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_EMBEDDING_TOKENIZER`、`OPENAI_EMBEDDING_DIMENSION`、`OPENAI_EMBEDDING_MAX_TOKENS`。
- CodeChunker 缺可选依赖时自动回退到 `RecursiveChunker`。
- 历史 Alembic 迁移归档在 `ty_backend/alembic/versions_legacy`，当前基线为 `ty_backend/alembic/versions/86ef51dfe776_init.py`。
- 前端需配置 `NEXT_PUBLIC_AUTH_TOKEN` 或 localStorage 中的 `auth_token`。
