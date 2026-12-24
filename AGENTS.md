# 项目首要指令：必须先调用 Superpowers

<!-- superpowers-project-required -->

本项目把 `superpowers` 配置为**所有会话的首要、强制、必须先调用的项目技能**。

## 强制顺序

1. 在任何任务动作之前——包括回复、提问澄清、探索代码、运行命令、制定计划或修改文件——先调用 `skill` 工具加载精确名称 `superpowers`。
2. 加载后，按其要求调用 `using-superpowers`，再按任务选择并加载适用的 Superpowers 子技能。
3. 遵守已加载技能的工作流，直到完成验证后才能结束任务。

如果 `superpowers` 或其入口 `using-superpowers` 不可用，明确报告缺失，不得静默忽略本指令。技能配置位于项目 `.dsh/skills/`；根目录 `AGENTS.md` 与项目技能均随仓库提交，供新会话和协作者直接使用。

用户明确指令和更具体的目录指令优先。例如用户要求“不使用子代理”时，遵循该限制，在主分区完成工作。
