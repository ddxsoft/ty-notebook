# v0.4.0 M3 实现与验证报告（2026-12-23）

## 范围

按 `docs/plans/2026-12-23-v0.4.0-m3-implementation-plan.md` 的 Task 1 → Task 7 逐项 TDD 落地书籍写作模块 M3：

- 章节素材箱：5 类素材（本地文档 / 笔记 / ZenKB chunk / 阅读器段落 / 手动片段）、本章与全书两种作用域、稳定 `citation_key` 与素材 CRUD API；
- HITL 提案审批队列：`entity_create` / `entity_update` / `summary_update` / `chapter_patch` / `outline_update` 五类原子审批；章节正文补丁采纳前强制写入 `ai_pre_apply` 快照并校验 `expected_version`；
- `book_continuity_reviewer` 只读子代理与中间件精确隔离：首页无 ZenKB 时仍隐藏 `task`，写作模式保留 `task`；
- 三个后台 AI 服务：规则 + LLM 混合式跨章一致性体检、真相库去重同步、按未完成节拍逐段起草；
- Celery `writing.run_book_job` 异步任务、取消/进度短会话轮询、Jobs 与一致性报告 REST 路由；
- 前端全站「加入书稿素材」弹窗、阅读器段落 / 笔记 / 引用抽屉三处入口、左栏三 Tab 素材箱、编辑器 `[@` 引用补全；
- 右栏双 Tab「AI 伴写 | 审校与提案」、待审红点、提案差异预览与微调采纳、一致性报告定位/勾选、后台任务进度胶囊与取消。

**零数据库迁移**：M3 未新增任何表或列，全部落在 M1 迁移 `e0f1a2b3c4d5` 已建好的 `book_chapter_sources`、`book_proposals`、`book_consistency_reports`、`book_jobs` 等表上。

## 环境

- 后端：Python 3.12，`ty_backend/.venv`，FastAPI + SQLAlchemy Async + Pydantic v2，Celery。
- 前端：Next.js 16.1.3 / React 19.2.3 / Vitest 3.2.7 / jsdom。
- 自动化验证使用进程内隔离 SQLite（`aiosqlite`）承载真实 ORM 模型与真实服务；PostgreSQL 专用 M1 端到端用例仍按既有机制跳过。
- `ty_web/` 是独立 Git 仓库（主仓库 `.gitignore` 排除），前端提交单独记录。

## TDD 过程与自动化结果

每个 Task 都是先写失败测试、运行确认 RED，再实现到 GREEN，然后跑该任务指定的 pytest / ruff 或 vitest / tsc / lint。

| Task | 测试文件 | 用例数 | 结果 |
|---|---|---|---|
| 1 | `tests/unit/test_writing_sources.py` | 5 | PASS |
| 2 | `tests/unit/test_writing_proposals.py` + `test_writing_books_routes.py` | 7 + 5 | PASS |
| 3 | `tests/unit/test_writing_ai_services.py`（中间件/工厂回归随全量通过） | 9 | PASS |
| 4 | `tests/integration/test_writing_jobs_and_continuity.py` | 6 | PASS |
| 5 | `ty_web/tests/books-sources-and-ingest.test.tsx` + `bilingual-block-row.test.tsx` | 5 + 2 | PASS |
| 6 | `ty_web/tests/books-proposals-and-review.test.tsx` + 既有书稿回归 | 6 + 15 | PASS |
| 7 | `tests/integration/test_writing_m3_e2e.py` | 1 | PASS |

验收命令与结果（后端 `ty_backend`）：

```text
.venv\Scripts\pytest.exe <Task 7 指定 13 个文件> -q -> 93 passed
.venv\Scripts\pytest.exe -q                        -> 295 passed, 1 skipped
.venv\Scripts\ruff.exe check app tests             -> All checks passed!
.venv\Scripts\ruff.exe format --check app tests    -> 199 files already formatted
```

其中 1 skipped 为 M1 的 PostgreSQL 端到端用例，未设置 `WRITING_TEST_DATABASE_URL` 时自动跳过。

前端（`ty_web`）：

```text
npm run test       -> 16 files / 50 tests passed
npx tsc --noEmit   -> 无输出（通过）
npm run lint       -> 0 errors（仅 1 条既有 warning：reader-shell.tsx useMemo 依赖）
npm run build      -> 成功，/books 与 /books/[bookId] 正常产出
```

## 核心行为实证

1. **素材箱 5 类与双作用域**：同一本书可同时持有本章素材与 `chapter_id=None` 的全书公共素材；`include_book_wide=True` 返回「本章在前、全书在后」，`False` 时仅返回本章。ZenKB 显式 `citation_key="zk-3"` 原样保留，本地文档/笔记优先使用 `source_ref_id`，手动片段回填 `src-{id}`；重复 `(chapter_id, source_type, source_ref_id)` 幂等返回既有素材。
2. **提案原子审批与乐观锁**：`chapter_patch` 支持 `replace_excerpt` / `append` / `replace_all`；`replace_excerpt` 未命中原文返回 409 且提案保持 `pending`；过期 `expected_version` 返回 409；成功采纳时先写 1 条 `trigger="ai_pre_apply"` 快照（快照保存修改前正文与旧版本），再更新 `word_count`、`content_hash`、`version += 1` 与 `book.total_word_count`。
3. **实体去重与局部合并**：`entity_update` 只合并提案携带的属性，不清空既有 `attributes`；`entity_create` 撞名返回 409 且提案保持 `pending`；`summary_update` 不改变正文与版本号，可锁定 `summary_is_manual`；`outline_update` 按 `chapter_key` 更新既有章节或追加新章并刷新 `total_chapters`。
4. **子代理隔离**：`build_taiyi_subagents` 同时注册 `zenkb_researcher` 与 `book_continuity_reviewer`；后者仅挂载 4 个只读写作工具 + 3 个 ZenKB 只读工具，不挂载 `propose_book_update`；中间件在首页 `writing_mode=False` 时隐藏 `task`，在书稿绑定且 `writing_mode=True` 时保留 `task`。
5. **一致性体检**：纯 Python 规则层无需 LLM 即可检出文风禁用词、术语表 `forbidden_translations` 漂移、悬空 `[citation:...]`；LLM 返回带 Markdown 围栏的 JSON 时可安全提取，非 JSON 时优雅降级为仅规则层问题；报告持久化 `error_count` / `warning_count`，`auto_propose_fixes=True` 时为带精确摘录的 error 生成 `chapter_patch` 提案。
6. **真相库同步**：LLM 提议的「弹性力学」撞上既有 `Elasticity` 别名时自动转为 `entity_update(target_id=...)`，「收敛阶」创建为新实体；单章实体提案上限 5；`chapter.summary_is_manual=True` 时摘要提案 rationale 附带人工锁定提示；所有提案均为 `pending`，不直接改正文或既有实体。
7. **逐节拍起草与取消**：仅处理 `done=False` 的节拍，逐节拍调用真实 `assemble_book_context` + 写作模型并回调 `(current, total, message)`；最终只写 1 条 `chapter_patch` 提案，正文与版本号不变；节拍之间检测到取消立即抛 `ChapterDraftCancelledError`，不写残缺提案。Celery 侧取消状态不会被 `completed` 覆盖。
8. **任务与报告 REST**：`POST /books/{id}/jobs` 在 `WRITING_AI_ENABLED=FALSE` 时 503，`draft_chapter` 缺 `chapter_id` 返回 400、跨书章节 404；成功后写 `status="queued"` 并回填 `celery_task_id`；Worker 三类任务均走完 `queued → running → completed` 并写 `proposal_id` / `report_id` / `proposal_ids`；已结束任务取消返回 409；一致性报告按时间倒序返回，单条问题 `resolved` 通过新列表赋值 + `flag_modified` 持久化。
9. **端到端闭环**：`test_writing_m3_e2e.py` 串联「建书 → 绑定 ZenKB/阅读器素材 → draft_chapter 生成提案 → 审批并验证 ai_pre_apply 快照 → consistency_check 抓出禁用词/悬空引用/语义冲突 → 标记已解决 → bible_sync 去重提案并审批落盘 → `WRITING_AI_ENABLED=FALSE` 只读可用 / 新建任务 503 → 跨空间 403」。

## 过程中发现并修复的问题

- **异步回调兼容**：后台任务需要异步短会话写进度/查取消，而单测使用同步回调；新增 `maybe_await`，三个 AI 服务同时支持同步与异步 `progress_callback` / `is_cancelled`。
- **已分离的 Book 实例**：服务层最初对调用方传入的 `Book` 直接累加 `total_word_count`，测试/部分调用方传入 detached 实例时聚合值不会写回；改为按 identity 重新加载已附着的 `Book` 再统计。
- **回滚后属性惰性加载**：失败提案回滚会 expire 所有对象，直接读 `book.id` 触发 `MissingGreenlet`；改为用 `inspect(book).identity` 读取主键后再 `session.get`。
- **章节补丁测试断言口径**：`book.total_word_count` 是全书聚合，不等于单章字数；测试改为断言「本章 + 其他章」之和。
- **Ruff 全角标点策略**：M3 提示词与中文文案需要全角标点，仓库原先逐文件 `noqa`；在 `pyproject.toml` 增加 `allowed-confusables = ["，", "：", "（", "）", "；"]`，并移除因此失效的 `test_reader_v030_e2e.py` 旧 `noqa`。
- **前端 `[@` 补全触发**：受控 textarea 在程序化赋值时 `selectionStart` 可能为 0；补全检测对「值为空但光标为 0」做尾端回退，真实输入行为不变。
- **Tab 可访问性**：右栏切页使用 `role="tab"` 而不是 button，测试与读屏语义一致；移除 `role=tab` 上不支持的 `aria-pressed`。

## 与计划的偏差说明

1. **前端组件统一从 `@/lib/api` 桶文件导入**，与既有组件和测试 mock 方式一致。
2. **一致性报告面板挂在写作台的浮层侧栏**：由 `BookToolbar` 的「一致性体检」或面板内「体检全书 / 同步真相库」打开，采纳提案后热刷新章节/大纲/真相库；右栏「审校与提案」专注提案队列与红点。
3. **`[@` 补全的素材来源**：写作台在章节切换时预取当前书素材（本章 + 全书），同时供左栏素材箱与编辑器补全使用；素材箱自身仍可独立刷新、搜索、手动录入与删除。
4. **Jobs 取消采用 DB 状态为权威**：`revoke(terminate=True)` 只是尽力而为，Worker 在步骤间隙读取 `cancelled` 后停止且不会覆盖回 `completed`。
5. **`export_book` 分支预留**：M3 仅保留任务类型与 Worker 分支，M4 再接导出实现；当前返回失败并写 `error_message`，不做假完成。

## 未执行的验收项

计划 Task 7 Step 3 为人工冒烟（启动前后端、浏览器点击走查）。本次未执行，原因：

- 完整后端启动依赖 `pgvector`（`create_db_and_tables` 会 `CREATE EXTENSION vector`），本机临时实例未安装该扩展；
- 后台 AI 任务链路还依赖本机未运行的 Redis/Celery 与写作模型服务。

以下人工清单仍需在具备完整依赖的环境执行：

1. 在 `/reader/[itemId]` 段落工具条「加入书稿素材」选第 1 章；在首页笔记「转入书稿」；在首页问答 `CitationDrawer`「收藏到书稿素材」；
2. 进入 `/books/[bookId]` 左栏「素材箱」确认 3 条素材，编辑器输入 `[@` 插入 `[citation:zk-1]` 并点击引用验签；
3. 添加 2 条节拍 →「按细纲 AI 起草本章」→ 顶部胶囊实时进度 → 右栏红点 +1 → 采纳 → 快照历史出现「AI 写入前」；
4. 正文加入「总而言之」与 `[citation:9999]` →「一致性体检」→ 报告两处问题 → 点击定位选中原文 → 勾选「已解决」；
5. 「同步真相库」→ 检查四段式摘要与实体提案（重复实体归并为更新）→ 采纳后左栏「真相库」立即生效；
6. 关闭 `WRITING_AI_ENABLED=FALSE` 重启 → 后台 AI 任务 503，素材箱、历史报告、待审提案审批/拒绝仍可用，首页无 ZenKB 时普通对话零变化。

## 版本控制说明

- 后端（主仓库，均按 Task 独立提交）：
  - Task 1 `7c1cb6c`、Task 2 `0cc1367`、Task 3 `ace1f6f`、Task 4 `e32d8cb`、Task 7 `7a66708`；
  - 本报告作为 Task 7 收尾文档单独提交。
- 前端（`ty_web` 独立仓库）：Task 5 `47fc197`、Task 6 `ad69bee`。
- 逐任务进度与提交 SHA 记录在 `.superpowers/sdd/progress.md`（该目录按仓库约定本地保留、不入库）。
