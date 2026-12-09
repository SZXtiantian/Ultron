# 欢迎使用 Agentic OS

Agentic OS 将自然语言客户端、可组合的机器人 SDK 和调用级调度内核连接起来。用户可以讨论任务，也可以让客户端生成完整 Python 脚本，通过 SDK 与 App 执行任务。

当前版本为 `0.3.1.dev1`，SDK 契约版本为 `4`。文档对应本仓库实现，原型版本的 `AgentContext`、`ctx.*` 和独立 bridge 工作空间已不再使用。

## 从哪里开始

| 目标 | 文档 |
| --- | --- |
| 安装并使用模拟后端 | [安装](getting-started/installation.md)、[快速开始](getting-started/quickstart.md) |
| 使用终端客户端 | [对话、任务与上下文](client/overview.md)、[命令行](client/commands.md) |
| 了解系统如何执行任务 | [整体架构](agentic-runtime/architecture.md)、[任务执行流程](agentic-runtime/overview.md) |
| 开发应用 | [App 开发](agentic-app/develop-agent-apps.md)、[App Manifest](agentic-app/app-manifest.md) |
| 查阅接口 | [SDK 概览](sdk/overview.md) |
| 接入真实机器人 | [ROS 接入](getting-started/ros.md) |

## 当前能力

公共 SDK 分为 `sdk.robot`、`sdk.system` 和 `sdk.llm`。Robot SDK 提供图像、点云、坐标变换、反馈、运动学、机械臂计划、关节及夹爪控制；业务识别和抓取流程由 App 实现。

内置 `inspect_station` 读取当前位置状态并采集图像，不导航；`pick_block` 按颜色定位并执行开爪、接近、下降、闭合，不自动抬升或放置，也没有独立的抓取成功检测。

默认使用模拟后端并禁止运动。真实 ROS 后端依赖明确配置的 ROS 环境、厂商接口和标定；并非对任意机器人零配置适用。模拟成功、规划成功和命令完成分别代表不同事实。
