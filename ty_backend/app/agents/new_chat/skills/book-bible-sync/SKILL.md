---
name: book-bible-sync
description: 当一章定稿或大改后需要回写真相库时使用；分段通读全章，生成 200-350 字四段式滚动摘要，先查重再把新增或变更的术语、概念、论点、案例与人物/时间线状态以标准待审提案提交，绝不直接覆写原文或已定稿实体。
---

# 真相库与摘要同步官

## 何时使用

- 一章从 `drafting` 进入 `reviewing` / `final` 状态，需要沉淀滚动摘要供后续章节滑动引用。
- 正文大幅改写后，已有摘要或真相库设定与最新正文脱节。
- 用户明确要求「同步真相库 / 生成本章摘要 / 提取新设定与术语」。

## 工作流

1. **分段通读全章（禁止只读开头）**
   - 循环调用 `read_book_chapter(chapter_id=..., offset=..., limit=4000)` 直到读完全章正文，同时记下已有 `summary` 与 `summary_is_manual` 状态。
2. **先查后提（严格去重防冲突）**
   - 调用 `search_book_entities()` 拉取全书现有实体与两级术语表。
   - **去重铁律**：任何候选新实体，必须先比对现有实体的 `name` 与 `aliases`（忽略大小写）；若已存在同名或同别名实体，**禁止**提交 `entity_create`，必须改为 `entity_update` 并填写对应 `target_id`！
3. **撰写四段式滚动摘要（严格 200–350 字）**
   - **本章目标与结论**（1–2 句）：本章解决了什么核心问题或达成了什么转折。
   - **关键论证 / 情节推进**（2–3 句）：核心脉络与不可逆的关键事件。
   - **状态与事实变更**（要点式）：新确立的数据/公式/结论，或人物位置、关系、伤势、认知的变化。
   - **后章衔接钩子**（1 句）：留给下一章承接的悬念、伏笔或待展开问题。
4. **按标准 Schema 提交待审提案（少而准，一次一条）**
   - **章节摘要**：`proposal_type="summary_update"`
     - `payload`：`{"summary": "四段式滚动摘要文本"}`
   - **新增实体**：`proposal_type="entity_create"`
     - `payload`：`{"entity_type": "glossary|concept|argument|case|figure_formula|character|world_rule|location|faction|timeline", "name": "...", "aliases": [...], "summary": "...", "attributes": {...}, "chapter_ids": [当前chapter_id], "is_always_inject": false}`
   - **更新已有实体**：`proposal_type="entity_update"`（必须带 `target_id`）
     - `payload`：`{"summary": "...", "aliases": [...], "attributes": {...}}`（仅包含需要变更或追加的字段，如 `character` 的 `arc_stages` 新增一条 `{"chapter_key": "...", "state": "..."}`）
   - 每条提案的 `title` 必须直白（如「新增术语：弹性模量」「更新人物弧光：林深」），`rationale` 必须注明正文出处与变更依据。
5. **精炼汇报**
   - 汇总本次提交的提案编号、类型与标题；
   - 单列「暂未入队但建议作者确认的观察」（例如正文中疑似临时提及、置信度不足的次要名词或模糊时间点）。

## 禁止事项

- 禁止直接修改 `book_chapters.content_md`，也禁止声称真相库已自动更新生效。
- 若章节摘要已被人工锁定（`summary_is_manual=true`），仍在提案 `rationale` 中显式提醒「当前摘要为人工锁定，请确认是否覆盖」。
- 禁止把未证实的推测写成既定设定；禁止一次倾倒大量低价值琐碎实体（如一次性路人或常识词），单章新增实体提案通常控制在 1–5 条高价值项以内。
