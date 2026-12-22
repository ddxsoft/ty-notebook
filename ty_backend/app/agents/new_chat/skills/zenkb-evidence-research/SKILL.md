---
name: zenkb-evidence-research
description: 当问题需要跨文档、多跳推理、权威或最新证据，且本地知识库不足或需要与 ZenKB 交叉核验时，使用只读 ZenKB 工具和 zenkb_researcher 子代理完成证据调研。
---

# ZenKB 证据调研

## 何时使用

- 单跳问题且本地知识库已有充分证据时，直接使用 `search_knowledge_base`，不要委派。
- 问题涉及多个实体、跨文档比较、时间线、冲突观点，或本地结果不足时，优先使用本工作流。
- 需要聚焦的多跳检索时，主代理调用：
  `task(subagent_type="zenkb_researcher", description="子问题、范围、关键实体与所需证据")`
  子问题应自包含；研究子代理只返回精炼结论与引用，不返回冗长检索原文。

## 调研步骤

1. 将问题拆成 2 至 4 个可验证子问题，标出关键实体、同义词、时间或版本约束。
2. 使用 `search_zenkb` 逐项检索，优先缩小 collection、tags 与查询范围；不要凭记忆补写事实。
3. 对标注截断或上下文不足的片段，调用
   `expand_zenkb_chunk(citation_key="zk-N", before=1, after=1)` 核验相邻证据；
   必要时用 `read_zenkb_document(citation_key="zk-N", cursor=...)` 逐页阅读。
4. 交叉检查关键事实与冲突证据：区分原文结论、推断和未知项。若证据标记为
   `superseded`，应明确说明它是历史版本、已被替代，不能把它当作当前事实的唯一依据；
   继续寻找新版本或给出带保留的表述。
5. 综合结论时把每个事实绑定到对应来源；证据不足时直说不确定，不编造来源。

## 双源引用规范

- 本地知识库片段使用原始整数句柄：`[citation:123]`。
- ZenKB 片段只能使用工具返回的短句柄：`[citation:zk-1]`、`[citation:zk-2]`。
- 不把 document_id、collection_id、chunk UUID 或长签名 reference 当作引用句柄。
- 不修改、不猜测句柄；只有当对应片段确实支持该句时才引用。
