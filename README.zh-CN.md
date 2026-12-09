<p align="center"><a href="gitbook/.gitbook/assets/ultron-transparent-hd.png"><img src="gitbook/.gitbook/assets/ultron-robot.png" alt="Ultron 机器人" width="128" height="128"></a></p>

<h1 align="center">Ultron · 具身智能操作系统</h1>

<p align="center"><strong lang="zh-CN">简体中文</strong> · <a href="README.md" lang="en">English</a></p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="gitbook/zh/README.md">中文文档</a> ·
  <a href="gitbook/en/README.md">English Docs</a> ·
  <a href="gitbook/zh/sdk/overview.md">SDK 参考</a> ·
  <a href="gitbook/zh/agentic-app/develop-agent-apps.md">开发 App</a>
</p>

<p align="center">
  <a href="gitbook/zh/getting-started/installation.md"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&amp;logoColor=white"></a>
  <a href="gitbook/zh/getting-started/ros.md"><img alt="ROS 2" src="https://img.shields.io/badge/ROS-2-22314E?logo=ros&amp;logoColor=white"></a>
  <a href="LICENSE"><img alt="Apache License 2.0" src="https://img.shields.io/badge/License-Apache%202.0-4E7D32"></a>
  <a href="https://github.com/SZXtiantian/Ultron/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/SZXtiantian/Ultron?style=flat&amp;logo=github"></a>
</p>

Ultron 是一个面向具身智能的操作系统。它的出发点是让开发者围绕人的意图构建应用，让不同形态的机器人用各自的感知与行动能力完成同一个任务。我们希望，用自然语言表达的目标，能跨越设备与场景，成为物理世界中可执行的行动。

<a name="系统架构"></a>

## 🧩 系统架构

[![Ultron 总体架构：用户指令与环境信息进入具身编译器，生成的策略通过 SDK 和内核访问底层操作系统与机器人硬件](gitbook/.gitbook/assets/ultron-architecture.png)](gitbook/.gitbook/assets/ultron-architecture.png)

图中从上到下展示了 Ultron 的总体设计。以下是当前仓库中，一条巡检指令实际经过的路径。

| 层次 | 巡检任务如何经过这一层 | 实现入口 |
| --- | --- | --- |
| 应用与技能库 | `inspect_station` 封装当前工位的巡检逻辑。App 是可执行代码，同名 Skill 向规划器说明它需要的参数和能返回的结果。 | [巡检 App](apps/inspect_station/main.py) · [巡检 Skill](skills/app/inspect_station/SKILL.md) |
| 具身编译器 | 客户端结合用户指令、上下文和可用能力选择 App 或组合 SDK 调用，生成并校验 Python 策略。 | [客户端](client/src) · [策略校验](agentic/execution/policy.py) |
| Ultron SDK | 巡检 App 依次调用 `sdk.robot.status()` 和 `sdk.robot.snapshot()`。其他任务也可调用系统服务、语言模型和会话记忆。 | [类型化接口](agentic/sdk) |
| Ultron Kernel | 内核以单次 SDK 调用为调度单位，检查依赖、权限和资源占用。例如，来自不同会话的请求竞争同一独占设备时，需要排队。 | [内核实现](agentic/kernel) · [调度机制](gitbook/zh/kernel-modules/scheduler.md) |
| 操作系统与硬件 | 适配器将调用交给配置的后端。默认 mock 返回模拟结果，Linux 上的 ROS 后端可从配置的相机话题采集图像。 | [适配器](agentic/adapters) · [ROS 接入](gitbook/zh/getting-started/ros.md) |

当前内核已接入模型、记忆、感知和操作队列，导航、存储和离身工具队列仍为预留接口。图中的配送应用和多种机器人形态体现了架构的扩展方向。部署后可用 `agentic sdk list` 查看当前后端提供的能力。[队列与资源设计](gitbook/zh/agentic-runtime/capability-design.md)

<a name="快速开始"></a>

## 🚀 快速开始

### 运行第一次模拟巡检

准备 Python 3.10 或更新版本，并选择一个空目录作为安装位置。下面是 Bash 命令。安装器会创建虚拟环境、下载 Node.js 并构建客户端，需要能访问 Python 和 npm 软件源以及 nodejs.org。

```bash
git clone https://github.com/SZXtiantian/Ultron.git
cd Ultron
python deploy/install.py --root "$HOME/ultron"
export PATH="$HOME/ultron/bin:$PATH"

agentic sdk call system.info
agentic app run inspect_station --args '{"station":"demo"}' --json
```

第一条 `agentic` 命令查询主机信息。第二条在默认 mock 后端运行巡检，无需机器人或模型密钥。返回结果中的 `station_label` 为 `demo`，`navigated` 为 `false`，表示在当前位置采集；`frame` 包含模拟帧信息。Windows 用户可从安装目录的 `bin\agentic.cmd` 启动。[安装说明](gitbook/zh/getting-started/installation.md)

### 用自然语言生成策略

在安装目录的 `config/agentic.toml` 中填写 `[llm]` 的 `base_url` 和 `model`，并通过环境变量 `AGENTIC_LLM_API_KEY` 提供密钥。[模型配置](gitbook/zh/getting-started/environment-variables.md)

```bash
agentic plan "记录当前工位 demo 的状态并拍一张照"
```

`agentic plan` 会生成、校验并保存脚本，供执行前查看。复用巡检 App 的策略可以写成这样：

```python
async def main(sdk, apps):
    return await apps.run("inspect_station", station="demo")
```

运行 `agentic` 可进入交互客户端，用 `/mode task` 切换到任务执行模式。通过 `agentic task list` 查看任务，通过 `agentic resource list` 查看设备资源的占用情况。[客户端指南](gitbook/zh/client/overview.md)

<a name="开发应用与接入硬件"></a>

## 🛠️ 开发应用与接入硬件

- **编写 App**　将业务逻辑封装为调用 SDK 的 Python 函数，用 `app.toml` 声明参数和配置，并编写 Skill 供模型选择和使用。仓库里的 `pick_block` 展示了如何组合 RGB 图像、点云和机械臂规划，定位指定颜色的木块。[App 开发指南](gitbook/zh/agentic-app/develop-agent-apps.md) · [色块抓取示例](gitbook/zh/agentic-app/pick-block.md)
- **连接真实设备**　在 Linux 上配置 ROS 环境、相机话题和机器人参数后，可先验证图像和状态读取。真实运动默认关闭，启用后默认逐次请求操作者确认。[配置示例](config/agentic.example.toml) · [权限与执行记录](gitbook/zh/agentic-runtime/permissions-safety-audit.md)

<a name="许可证"></a>

## 📄 许可证

[Apache License 2.0](LICENSE)
