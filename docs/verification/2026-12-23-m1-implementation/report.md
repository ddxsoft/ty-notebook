# v0.4.0 M1 实现与验证报告（2026-12-23）

## 范围

按 `docs/plans/2026-12-23-v0.4.0-m1-implementation-plan.md` 的 Task 1 → Task 7 逐项 TDD 落地书籍写作模块 M1：

- 写作域 8 张 PostgreSQL 表、`WRITING_*` 三级开关与可逆 Alembic 迁移；
- 四种书型模板、中英混合字数统计、快照 Diff / 裁剪 / 回滚服务；
- 书目与多级卷/章/节大纲树业务规则（乐观锁、防环、连续排序）；
- `/api/v1/books/*` REST 契约与 RBAC 空间隔离；
- `TopBar`「写作」入口、`/books` 书架与四模板建书向导、`/books/[bookId]` 三栏写作台。

## 环境

- 后端：Python 3.12.10，`ty_backend/.venv`（`uv run --no-sync` 可用），SQLAlchemy Async + Alembic。
- 前端：Next.js 16.1.3 / React 19.2.3 / Vitest 3.2.7 / jsdom。
- 数据库：本机未运行 5433 业务库，改为在 `E:\taiyi-soft\ty-notebook\.pgtest` 临时初始化 PostgreSQL 15.13 实例（端口 55432，trust 认证），仅用于迁移与端到端验证，验证后整库删除。
- 该实例未安装 `pgvector`，因此 `alembic upgrade head` 从 base 全量跑不通（`CREATE EXTENSION vector` 失败）；改为建立 `user` / `searchspaces` / `reader_items` 最小前置表后 `stamp d9e0f1a2b3c4`，再单独升降级本次迁移，等价覆盖 M1 迁移的 DDL 与可逆性。
- 本机 `NO_PROXY` 含 `[::1]` 会让 httpx 解析失败（仓库 `tests/conftest.py` 已有同类规避）；迁移验证时用一次性脚本在进程内清理，未修改仓库配置。

## TDD 过程与自动化结果

每个 Task 都先写失败测试、确认失败原因，再实现到全绿。

| Task | 测试文件 | 用例数 | 结果 |
|---|---|---|---|
| 1 | `tests/unit/test_writing_models.py` | 3 | PASS |
| 2 | `tests/unit/test_writing_helpers_and_snapshots.py` | 7 | PASS |
| 3 | `tests/unit/test_writing_book_service.py` | 8 | PASS |
| 4 | `tests/unit/test_writing_books_routes.py` | 5 | PASS |
| 5 | `ty_web/tests/books-shelf.test.tsx` | 5 | PASS |
| 6 | `ty_web/tests/books-studio.test.tsx` | 6 | PASS |
| 7 | `tests/integration/test_writing_m1_e2e.py` | 1（真实 PostgreSQL） | PASS |

验收命令与结果（后端 `ty_backend`）：

```text
uv run --no-sync pytest -q            -> 224 passed, 1 skipped
python -m ruff check .                -> All checks passed
python -m ruff format --check app tests -> 173 files already formatted
```

其中 1 skipped 为 M1 集成测试，未设置 `WRITING_TEST_DATABASE_URL` 时自动跳过，保证默认套件不依赖外部数据库。

前端（`ty_web`）：

```text
npm run test      -> 12 files / 24 tests passed
npx tsc --noEmit  -> 无输出（通过）
npm run lint      -> 0 errors（保留 1 条既有 warning: reader-shell.tsx useMemo 依赖）
npm run build     -> 成功，新增路由 /books（静态）与 /books/[bookId]（动态）
```

## 迁移实证（PostgreSQL 15.13）

临时实例上执行：

1. `stamp d9e0f1a2b3c4` → `upgrade e0f1a2b3c4d5`：8 张表全部创建；唯一约束 `uq_book_chapter_key`、`uq_book_entity_name` 与 6 个查询索引存在；`books.linked_reader_item_id`、`book_jobs.chapter_id` 外键为 `ON DELETE SET NULL`（`confdeltype = n`），空间/书籍外键为 `CASCADE`（`c`）。
2. `downgrade d9e0f1a2b3c4`：8 张表全部删除（`book%` 表计数 0）。
3. `upgrade head`：再次创建 8 张表，`alembic current` 回到 `e0f1a2b3c4d5 (head)`。

结论：迁移满足计划中「upgrade / downgrade 均无损可逆」的要求。

## 端到端流程实证（真实 PostgreSQL）

`tests/integration/test_writing_m1_e2e.py` 通过 ASGI + 真实会话覆盖：

1. 建书（nonfiction，模板初始化）→ 4 个初始节点、`part-01 → ch-01/ch-02` 两级嵌套；
2. 在卷下新建 `ch-03` → 拖拽重排到 `ch-01` 之前 → `order_index` 连续 0..4、层级正确；
3. 首次保存正文/细纲/节拍（`expected_version=1`）→ `version=2`、字数与哈希重算；
4. 过期版本覆盖 → `409` 且返回 `current_version=2`，旧正文未被改写；
5. 手动快照 `初稿存档` → 再次改稿 → 快照列表按时间倒序，Diff `+1/-0` 行、`word_delta` 正确；
6. 回滚 → 正文还原、`version=4`，并自动生成 `pre_rollback` 保护快照（数据库中确认其正文为回滚前内容）；
7. 书籍 `total_word_count` / `total_chapters` 与章节表聚合一致；
8. 跨空间书目 → `403`；`WRITING_ENABLED=FALSE` → `/books/status` 仍 `200` 且三个子开关为 `false`，其余端点 `503`；
9. 删除书籍 → 章节与快照按外键 `CASCADE` 全部清除，再读 `404`。

## 过程中发现并修复的真实缺陷

- **回滚未提交**：`restore_chapter_from_snapshot` 只 `flush` 未 `commit`，在真实数据库上保护快照与还原正文会随请求会话回滚而丢失（单元测试用的是假会话，无法暴露）。端到端测试发现后补上 `commit`，并同步在单元测试中断言 `session.commits == 1`。

## 与计划的偏差说明

1. **字数示例**：计划里 `"有限元分析方法" → 6` 笔误，实际 7 个汉字；实现按「中文按字 + 英文/数字按词」规则计数，测试断言 7。
2. **`GET /books/templates` 的开关语义**：计划正文写「其余全部端点」返回 503，因此模板列表也受 `WRITING_ENABLED` 控制；`/books/status` 不受限。
3. **新增 `app/services/writing/stats.py`**：把 `recalculate_book_stats` 抽出供 `book_service` 与 `snapshot_service` 共用，避免循环导入；`book_service` 仍重新导出该函数，公开面与计划一致。
4. **模板初始大纲**：模板用嵌套 `children` 表达卷/章关系，`create_book_with_optional_template` 递归落库并写入连续 `order_index`（计划只给了扁平示例）。
5. **快照裁剪**：`autosave` 仅在正文显著变化或距上次快照超过 10 分钟时写入，避免每次防抖保存都产生快照；保留策略仍只裁剪 `autosave` / `ai_pre_apply`。
6. **前端编辑信息**：书架卡片与写作台书名均提供书目元信息编辑弹窗（书名/副标题/作者/目标字数/状态），未扩展文风指南编辑（按计划留待 M2）。
7. **前置格式问题**：`app/agents/podcaster/nodes.py`、`app/services/kokoro_tts_service.py`、`app/tasks/celery_tasks/podcast_tasks.py`、`app/utils/blocknote_converter.py` 在本次会话前就未通过 `ruff format --check`；为使计划中的验收命令全绿，做了纯格式化（无逻辑改动）。前端 `home-shell.tsx` 与 `reader-companion-drawer.tsx` 的 React 19「渲染期写 ref」错误也为既有问题，按官方建议移入 `useEffect` 修复。

## 未执行的验收项

计划 Task 7 Step 3 为人工冒烟（启动前后端、浏览器点击走查）。本次未执行，原因：

- 完整后端启动依赖 `pgvector`（`create_db_and_tables` 会 `CREATE EXTENSION vector`），本机临时实例未安装该扩展；
- 完整问答/翻译链路还依赖未在本机运行的 Embedding 与模型服务。

以下人工清单仍需在具备完整依赖的环境执行：顶栏进入 `/books`、两种模板建书后核对初始卷章、拖拽/缩进后刷新校验、分屏 KaTeX 渲染、手动快照 → Diff → 恢复后时间线出现「回滚前」快照、`WRITING_ENABLED=FALSE` 后 `/books` 降级且阅读器/问答无影响。

## 版本控制说明

仓库当前仍包含 v0.3.0 的大量未提交改动，且 `ty_web/` 整体处于未跟踪状态；M1 的前端改动依赖该整棵树，单独提交 M1 文件会形成不可构建的部分提交。因此本次未执行 `git commit`，等待确认提交范围后再提交。
