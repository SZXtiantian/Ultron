<h1 align="center">Ultron · 具身智能操作系统</h1>

<p align="center"><strong lang="zh-CN">简体中文</strong> · <a href="README.md" lang="en">English</a></p>

Ultron 让开发者用自然语言组合机器人的感知与操作能力。巡检时，规划器可以生成读取状态并拍照的 Python 策略，由内核调度各次 SDK 调用并记录结果。

[快速开始](#快速开始) · [中文文档](gitbook/zh/README.md) · [English Docs](gitbook/en/README.md) · [SDK 参考](gitbook/zh/sdk/overview.md) · [开发 App](gitbook/zh/agentic-app/develop-agent-apps.md)

## 系统架构

[![Ultron 总体架构：用户指令与环境信息进入具身编译器，生成的策略通过 SDK 和内核访问底层操作系统与机器人硬件](gitbook/.gitbook/assets/ultron-architecture.png)](gitbook/.gitbook/assets/ultron-architecture.png)

图中从上到下展示了 Ultron 的总体设计。以下是当前仓库中，一条巡检指令实际经过的路径。

| 层次 | 巡检任务如何经过这一层 | 实现入口 |
| --- | --- | --- |
| 应用与技能库 | 可选的 App 和 Skill 由用户安装。 | [通用接口](agentic/execution/apps.py) |
| 具身编译器 | 客户端结合用户指令、上下文和可用能力选择 App 或组合 SDK 调用，生成并校验 Python 策略。 | [客户端](client/src) · [策略校验](agentic/execution/policy.py) |
| Ultron SDK | 巡检策略 依次调用 `sdk.robot.status()` 和 `sdk.robot.snapshot()`。其他任务也可调用系统服务、语言模型和会话记忆。 | [类型化接口](agentic/sdk) |
| Ultron Kernel | 内核以单次 SDK 调用为调度单位，检查依赖、权限和资源占用。例如，来自不同会话的请求竞争同一独占设备时，需要排队。 | [内核实现](agentic/kernel) · [调度机制](gitbook/zh/kernel-modules/scheduler.md) |
| 操作系统与硬件 | 适配器将调用交给配置的后端。默认 mock 返回模拟结果，Linux 上的 ROS 后端可从配置的相机话题采集图像。 | [适配器](agentic/adapters) · [ROS 接入](gitbook/zh/getting-started/ros.md) |

当前内核已接入模型、记忆、感知和操作队列，导航、存储和离身工具队列仍为预留接口。图中的配送应用和多种机器人形态体现了架构的扩展方向。部署后可用 `agentic sdk list` 查看当前后端提供的能力。[队列与资源设计](gitbook/zh/agentic-runtime/capability-design.md)

## 快速开始

### 运行第一次模拟巡检

准备 Python 3.10 或更新版本，并选择一个空目录作为安装位置。下面是 Bash 命令。安装器会创建虚拟环境、下载 Node.js 并构建客户端，需要能访问 Python 和 npm 软件源以及 nodejs.org。

```bash
git clone https://github.com/SZXtiantian/Ultron.git
cd Ultron
python deploy/install.py --root "$HOME/ultron"
export PATH="$HOME/ultron/bin:$PATH"

agentic sdk call system.info
agentic sdk call robot.status --args '{}' --json
```

第一条 `agentic` 命令查询主机信息。第二条在默认 mock 后端运行巡检，无需机器人或模型密钥。返回结果中的 `station_label` 为 `demo`，`navigated` 为 `false`，表示在当前位置采集；`frame` 包含模拟帧信息。Windows 用户可从安装目录的 `bin\agentic.cmd` 启动。[安装说明](gitbook/zh/getting-started/installation.md)

### 用自然语言生成策略

在安装目录的 `config/agentic.toml` 中填写 `[llm]` 的 `base_url` 和 `model`，并通过环境变量 `AGENTIC_LLM_API_KEY` 提供密钥。[模型配置](gitbook/zh/getting-started/environment-variables.md)

```bash
agentic plan "记录当前工位 demo 的状态并拍一张照"
```

以下是通过 SDK 读取状态和拍照的策略。

```python
async def main(sdk, apps):
    status = await sdk.robot.status()
    photo = await sdk.robot.snapshot()
    return {"status": status, "photo": photo}
```

运行 `agentic` 可进入交互客户端，用 `/mode task` 切换到任务执行模式。通过 `agentic task list` 查看任务，通过 `agentic resource list` 查看设备资源的占用情况。[客户端指南](gitbook/zh/client/overview.md)

## 开发应用与接入硬件

- [编写可选 App](gitbook/zh/agentic-app/develop-agent-apps.md)
- **连接真实设备**　在 Linux 上配置 ROS 环境、相机话题和机器人参数后，可先验证图像和状态读取。真实运动默认关闭，启用后默认逐次请求操作者确认。[配置示例](config/agentic.example.toml) · [权限与执行记录](gitbook/zh/agentic-runtime/permissions-safety-audit.md)

## 许可证

[Apache License 2.0](LICENSE)
