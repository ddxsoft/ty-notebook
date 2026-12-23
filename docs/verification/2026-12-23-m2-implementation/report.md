# v0.4.0 M2 实现与验证报告（2026-12-23）

## 范围

按 `docs/plans/2026-12-23-v0.4.0-m2-implementation-plan.md` 的 Task 1 → Task 7 逐项 TDD 落地书籍写作模块 M2：

- 双模真相库（`book_entities` 10 类实体 CRUD）与「本书术语覆盖空间 `reader_glossary_terms`」两级融合；
- 分层 Token 预算的 `BookContextAssembler`、可选独立写作模型工厂（`LLM_WRITING_MODEL`）；
- `TaiyiContext` 扩展与中间件重构（写作模式工具门禁 + 修复无 ZenKB 时误隐藏 `task`）；
- 5 个写作工具与 4 个只读渐进式 `SKILL.md`；
- 划词行内改写（7 种指令 SSE）、大纲推导 SSE、`/api/v1/new_chat` 的 `book_id/chapter_id` 伴写上下文；
- 前端真相库面板、文风指南编辑器、划词流式 Inline Diff 采纳（自动生成 `ai_pre_apply` 快照）、右侧 AI 伴写抽屉与引用验签。

**零数据库迁移**：M2 未新增任何表或列，全部落在 M1 已建好的 8 张写作域表上。

## 环境

- 后端：Python 3.12，`ty_backend/.venv`，FastAPI 0.115.9 + Starlette 0.45.3，SQLAlchemy Async，Pydantic v2。
- 前端：Next.js 16.1.3 / React 19.2.3 / Vitest 3.2.7 / jsdom。
- 数据库：本次自动化验证使用进程内隔离 SQLite（`aiosqlite`）承载真实 ORM 模型与真实服务；PostgreSQL 专用 M1 端到端用例按既有机制跳过。

## TDD 过程与自动化结果

每个 Task 都是先写失败测试、确认失败原因，再实现到全绿；Task 1 另有复审与修复轮。

| Task | 测试文件 | 用例数 | 结果 |
|---|---|---|---|
| 1 | `tests/unit/test_writing_entities.py` | 21 | PASS |
| 2 | `tests/unit/test_book_context_assembler.py` | 6 | PASS |
| 3 | `tests/unit/test_writing_skills_middleware.py` | 6 | PASS |
| 4 | `tests/integration/test_writing_inline_ai.py` | 7 | PASS |
| 5 | `ty_web/tests/books-bible.test.tsx` | 5 | PASS |
| 6 | `ty_web/tests/books-ai-companion.test.tsx` | 5 | PASS |
| 7 | `tests/integration/test_writing_m2_e2e.py` | 1 | PASS |

验收命令与结果（后端 `ty_backend`）：

```text
.venv\Scripts\pytest.exe -q            -> 266 passed, 1 skipped
.venv\Scripts\ruff.exe check app tests -> All checks passed!
.venv\Scripts\ruff.exe format --check app tests -> 184 files already formatted
```

其中 1 skipped 为 M1 的 PostgreSQL 端到端用例，未设置 `WRITING_TEST_DATABASE_URL` 时自动跳过。

前端（`ty_web`）：

```text
npx vitest run     -> 14 files / 38 tests passed
npx tsc --noEmit   -> 无输出（通过）
npm run lint       -> 0 errors（仅 1 条既有 warning：reader-shell.tsx useMemo 依赖）
npm run build      -> 成功，/books 与 /books/[bookId] 正常产出
```

## 核心行为实证

1. **两级术语融合**：空间 `Elasticity → 弹性力学` 被本书 `elasticity → 弹性理论` 覆盖，结果 `scope="book"`、`overrides_space=True`；空间独有 `Finite Element` 保持 `scope="space"`。大小写不敏感且 `overrides_space` 以「插入本书项之前」的空间键集合判定。
2. **AI 覆写前保护快照**：`PUT /books/{id}/chapters/{cid}` 传 `snapshot_trigger="ai_pre_apply"` 时，先用**修改前**正文与旧版本写一条 `ai_pre_apply` 快照，再以 `expected_version` 乐观锁写入新正文；过期版本返回 409 且正文不变。
3. **分层预算组装**：固定锚点层（书名 + 文风禁用词 + 精简目录）永不裁剪；1500 token 小预算下总估算 token 不超预算，实体按 `is_always_inject` > 显式绑定 > 名称/别名命中排序截断，术语上限 30 条，正文只保留尾部窗口。
4. **写作模式门禁**：`writing_mode=False` 或 `book_id is None` 时 5 个写作工具全部隐藏；写作模式下注入 `<writing_workspace_context>` 并保留 `task`（存在非 ZenKB 子代理时），仅过滤 ZenKB 工具。
5. **提案队列只写待审**：`propose_book_update` 只写 `book_proposals(status="pending")` 并推送 `book_proposal_created` 事件，测试断言章节正文与既有实体未被改动。
6. **SSE 契约**：划词流按 `start → delta* → done`（含行级 diff 与 `citation_map`）输出；客户端中途关闭会关闭上游 LLM 流，无未捕获异常。
7. **降级**：`WRITING_AI_ENABLED=FALSE` 时划词与大纲接口 503、真相库 CRUD 仍 200、前端不显示划词工具条且伴写抽屉展示降级文案。

## 过程中发现并修复的问题

- **RUF001/RUF002 全角标点**：仓库 lint 对代码中全角标点报错（既有代码一律规避）。新增 Python 文件统一改 ASCII 标点，语义不变。
- **UP031/SIM108/N818/N801**：新文件按仓库规则改写，无行为变化。
- **`overrides_space` 自污染**：初版以可变合并字典判定，同名大小写变体可能误标 `overrides_space=True`；复审后改为先快照空间键。
- **`attributes` 校验不全**：初版漏了 `case.key_data`、`world_rule.exceptions`、`timeline.story_time/consequences`、`character.arc_stages/relations` 结构；复审后补齐并加负例。
- **`entity_type` 非法值返回 422**：改由服务层统一校验，空/超长/非字符串均返回 400。
- **划词工具条点击即消失**：初版 `onBlur` 清空选区会在点击按钮瞬间卸载工具条；改为不依赖 blur，并在工具条根节点 `onMouseDown` 阻止默认。
- **既有 books-studio 用例回归**：新增的 `getWritingStatus()` 调用在旧用例未 mock 时 `.catch` 抛错；改为 `Promise.resolve().then(...).catch(null)` 容错。

## 与计划的偏差说明

1. **前端组件统一从 `@/lib/api` 桶文件导入**，与既有组件一致（便于单一 mock 覆盖），而非计划文本中的 `@/lib/api/books` 直连。
2. **健康检查容错**：`getWritingStatus()` 失败时按「AI 可用」降级，避免状态接口抖动导致写作台不可用。
3. **真相库面板维度开关采用本地乐观状态 + 失败回滚**，父组件回传后仍然同步，避免上抛 book 缺失时 UI 不一致。
4. **写作工具 `search_book_entities` 复用 Task 1 服务**，未在工具层重复实现两级合并逻辑。

## 未执行的验收项

计划 Task 7 Step 3 为人工冒烟（启动前后端、浏览器点击走查）。本次未执行，原因：

- 完整后端启动依赖 `pgvector`（`create_db_and_tables` 会 `CREATE EXTENSION vector`），本机临时实例未安装该扩展；
- 完整问答/划词链路还依赖本机未运行的 Embedding 与模型服务。

以下人工清单仍需在具备完整依赖的环境执行：

1. 左栏「真相库」新增本书术语（覆盖空间同名术语）与强制注入论点，文风指南设禁用词「总而言之」；
2. 选中含机械套话的正文 → 「去 AI 味」→ 流式生成与红绿 Inline Diff → 「采纳（自动留快照）」→ 快照历史出现 `AI 写入前` 保护快照且可一键回滚；
3. 右侧「AI 伴写」→「从知识库补一条论据」→ 观察工具调用与 `[citation:...]` → 点击引用弹出 `CitationDrawer` 验签 → 「插入到光标处」落盘；
4. 切小说书型 → 真相库自动呈现「人物 / 世界观 / 时间线 / 地点 / 组织」，并可用「自定义维度」自由组合；
5. `.env` 设 `WRITING_AI_ENABLED=FALSE` 重启 → 划词与伴写降级、手工写作/快照/真相库完全可用、首页普通对话不暴露任何写作工具。

## 版本控制说明

仓库当前仍包含 v0.3.0 以来大量未提交改动，`ty_web/` 整体处于未跟踪状态。M2 的改动与 M1 同属一棵待提交的树，单独提交 M2 文件会形成不可构建的部分提交，因此本次未执行 `git commit`，等待确认提交范围后再提交。

过程材料（任务简报、逐任务报告、进度台账、审查用文件快照）保留在 `.superpowers/sdd/`。
