---
name: book-bible-sync
description: 当一章定稿或大改后需要回写真相库时使用；生成 200-350 字结构化章节摘要，并把新增术语、概念、论点、案例与人物状态变化作为待审提案提交，绝不覆写已定稿实体。
---

# 真相库与摘要同步官

## 何时使用

- 一章从 `drafting` 进入 `reviewing` / `final` 之后。
- 正文大改后，摘要与设定已与正文脱节。
- 用户明确说「同步一下真相库 / 更新摘要 / 提取新设定」。

## 工作流

1. **读全章**：`read_book_chapter(chapter_id=..., offset=0, limit=...)` 分段读完，
   不要只看开头就下结论。
2. **写滚动摘要（200–350 字）**，固定四段式：
   - 本章目标与结论（1–2 句）
   - 关键论证 / 情节推进（2–3 句）
   - 新增或改变的事实、数据、设定（要点式）
   - 与前后章的衔接钩子（1 句）
3. **识别增量**，逐类判断是否需要提案：
   - 新术语 / 术语译法变更 → `entity_create` / `entity_update`（`entity_type="glossary"`）
   - 新核心概念、论点、案例 → `entity_create`
   - 人物状态、关系、动机变化 → `entity_update`（`entity_type="character"`）
   - 世界观规则、时间线事件 → `entity_create` / `entity_update`
   - 摘要本身 → `summary_update`，`payload={"summary": "..."}`
4. **提交提案**：全部通过 `propose_book_update` 写入待审队列，一次一个提案，
   标题写清「新增/更新 什么」，`rationale` 附上正文位置与理由。
5. **汇报**：列出本次提交的提案标题与编号，以及「未提交但值得作者注意」的观察。

## 禁止事项

- 禁止直接改写 `book_chapters.content_md`。
- 禁止覆写已定稿（`final`）实体；发现冲突时用 `entity_update` 提案说明差异。
- 禁止把推测写成设定：证据不足的内容标注「待确认」，不要入队。
- 禁止一次提交大批低置信度提案；宁可少而准。
