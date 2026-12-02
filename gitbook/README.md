# Agentic OS 文档

面向机器人的 Agent 客户端与调用级调度内核。客户端通过 LLM 理解任务、生成完整 Python 脚本；脚本组合类型化 SDK 和可执行 App，所有 SDK 操作经过 Kernel 调度及后端适配器。

- [中文文档](zh/README.md)
- [English documentation](en/README.md)

## 阅读顺序

[安装](zh/getting-started/installation.md) → [快速开始](zh/getting-started/quickstart.md) → [整体架构](zh/agentic-runtime/architecture.md) → [SDK](zh/sdk/overview.md) / [App 开发](zh/agentic-app/develop-agent-apps.md)

当前文档对应 `0.3.0.dev1`，SDK 契约版本 `4`。公共领域为 `sdk.robot`、`sdk.system`、`sdk.llm`。原型的 `AgentContext/ctx.*` 与旧模块说明已更新为现有实现，不提供旧版本兼容层。

默认 mock 后端无需 ROS；真实设备接入需要显式环境及硬件配置。当前版本仍在开发，详见[权限与执行边界](zh/agentic-runtime/permissions-safety-audit.md)。
