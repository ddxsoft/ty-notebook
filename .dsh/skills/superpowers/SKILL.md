---
name: superpowers
description: 项目首要必调技能。开始任何会话、回答、澄清、规划、搜索或修改前，必须先加载本入口，再按 using-superpowers 选择并执行相关 Superpowers 技能。
---

# Superpowers 项目入口

本项目将 Superpowers 设为**首要、强制、先于其他动作**的技能入口。只要你是本项目的代理，就必须先加载本技能；不要先解释、探索、计划或修改，也不要等任务看起来“足够复杂”才使用。

## 立即执行

1. 调用 `skill` 工具，使用精确名称 `using-superpowers`，完整阅读并遵循其规则。
2. 按 `using-superpowers` 的要求，在作任何回复或动作前，从本项目 `.dsh/skills/` 暴露的技能中选择并加载所有适用技能。常见入口：
   - 执行已有实施计划：`executing-plans`
   - 修复缺陷或调查异常：`systematic-debugging`
   - 实现功能或修复：`test-driven-development`
   - 收尾前验证：`verification-before-completion`
   - 需要评审：`requesting-code-review` / `receiving-code-review`
3. 宣布“Using <技能名> to <目的>”，逐项遵守已加载技能的检查清单。

## 边界

- 用户当前消息中的明确限制优先。例如用户要求“不用子代理”时，不加载或执行任何派生子代理的步骤，直接在主分区工作。
- 更具体的项目指令（例如 `ty_backend/AGENTS.md`）和用户指令不得被技能绕过；有冲突时遵守更高优先级指令，并明确说明。
- 若 `using-superpowers` 暂时不在技能目录中，直接读取相邻的 `using-superpowers/SKILL.md`（相对本项目 `.dsh/skills/`）；若文件也不可用，停止实质性工作并报告缺失，禁止默默跳过。

Superpowers 上游版本与许可证见同目录 `UPSTREAM.md` 和 `LICENSE`。
