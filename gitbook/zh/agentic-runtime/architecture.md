# 整体架构与边界

```mermaid
flowchart TD
    User[用户] --> Client[客户端：对话、上下文、LLM 规划]
    Client --> Policy[完整 Python 任务脚本]
    Skills[SDK Skill / App Skill] --> Client
    Policy --> Apps[可执行 App]
    Policy --> SDK[类型化 SDK]
    Apps --> SDK
    SDK --> Gateway[本地认证通信]
    Gateway --> Kernel[Kernel：任务、调度、资源、许可、记录]
    Kernel --> Services[领域服务]
    Services --> Adapters[ROS / mock / 模型适配器]
    Adapters --> Hardware[底层 ROS 与设备]
```

## 各层责任

| 层 | 负责 | 实现位置 |
| --- | --- | --- |
| 客户端 | 对话循环、上下文、模式、调用模型规划与总结、步骤显示 | `client/src/` |
| 执行层 | 脚本语法校验、独立任务进程、App 加载、TUI 私有管道 | `agentic/execution/` |
| SDK | 类型化领域方法、请求/结果、调用句柄、契约 | `agentic/sdk/` |
| 协议 | 内部 JSON 编解码、本机认证 RPC | `agentic/protocol/` |
| Kernel | 能力登记、多任务生命周期、调用级调度、资源、许可、事件 | `agentic/kernel/` |
| 领域服务 | 将已调度调用交给后端，不递归调用公共 SDK | `agentic/kernel/services/` |
| 适配器 | ROS、模拟设备和模型供应商差异 | `agentic/adapters/` |
| App | 开发者编写的组合业务，可调用 SDK，不嵌套 App | `apps/` |
| Skill | 给模型的接口知识和 App 使用说明，不执行、不嵌套 | `skills/sdk/`、`skills/app/` |

## LLM 的责任

客户端模型理解用户请求，选择 App 或组合 SDK 与 App，生成完整脚本；执行后根据记录形成回复。模型不生成底层实时控制循环，不作为反馈传感器，也不能批准自己的动作。`sdk.llm.chat` 是给 App/任务使用的文本与图像理解能力，与客户端本身的规划调用是两个入口。

## 硬件边界

App 的硬件访问统一通过 SDK 进入 Kernel；`rclpy` 与厂商消息依赖限制在 ROS 适配器。原型的独立 `ros2_bridge_src` 已由包内适配器替代。Agentic 不接管底层 ROS 启动服务，也不提供完整的实时控制或碰撞规划。

任务脚本是受限 Python，App 是受信任代码。当前进程隔离不是生产级安全沙箱，不能把不可信第三方 App 当成受限制的脚本。
