# Agentic OS

**用自然语言组合机器人能力，以单次 SDK 调用为单位执行与调度。**

Agentic OS 由终端 Agent 客户端和调度内核组成。客户端负责对话、上下文和 LLM 规划；任务以完整 Python 脚本执行，调用类型化 SDK 或开发者编写的 App。Kernel 统一处理调用契约、依赖、七类逻辑队列、资源互斥、运动许可、确认、超时和记录。

[中文文档](gitbook/zh/README.md) · [English Docs](gitbook/en/README.md) · [快速开始](gitbook/zh/getting-started/quickstart.md) · [SDK 参考](gitbook/zh/sdk/overview.md) · [开发 App](gitbook/zh/agentic-app/develop-agent-apps.md)

## 工作方式

```mermaid
flowchart LR
    User[用户] --> Client[客户端 / LLM]
    Skills[SDK Skill + App Skill] --> Client
    Client --> Policy[完整 Python 脚本]
    Policy --> App[可执行 App]
    Policy --> SDK[类型化 SDK]
    App --> SDK
    SDK --> Kernel[Kernel 调度]
    Kernel --> Adapters[ROS / mock / 模型适配器]
```

| 组成 | 责任 |
| --- | --- |
| 客户端 | 中文 TUI、连续对话、上下文压缩、对话/任务模式、步骤显示与结果回复 |
| SDK | `sdk.robot`、`sdk.system`、`sdk.llm`、`sdk.memory` 的类型化方法、输入和结果 |
| App | 可复用的业务代码，通过 SDK 组合功能，不嵌套调用 App |
| Skill | 向模型说明 SDK 和 App 的知识文档，不执行代码、不嵌套 Skill |
| Kernel | 以单次 SDK 提交为单位，处理依赖、资源、许可、确认和生命周期 |
| 适配器 | 接入 ROS、模拟设备和兼容 Chat Completions 的模型服务 |

已有 App 能完成请求时可直接复用；需要组合时，由外层脚本调用 App 与 SDK。目标识别、抓取几何与步骤属于 App，通用感知和硬件控制属于 SDK。

## 安装与开始

要求 Python 3.10+。从仓库根目录安装到一个**空目录**：

```bash
python deploy/install.py --root "$HOME/agentic_os"
export PATH="$HOME/agentic_os/bin:$PATH"
agentic sdk call system.info
```

安装器创建 Python 虚拟环境，下载并校验 Node 24.16.0，构建客户端；需要访问 Python/npm 软件源和 nodejs.org。代码、运行时、配置和数据都放在指定根目录，不修改系统服务或 shell 配置。无需手动激活虚拟环境。Windows 入口为 `bin/agentic.cmd`；真实 ROS 后端要求 Linux。

在部署目录 `config/agentic.toml` 配置模型：

```toml
[llm]
base_url = "https://api.example.com/v1"
model = "your-model-id"
api_key_env = "AGENTIC_LLM_API_KEY"
json_mode = true
timeout = 60
```

通过同名环境变量或部署目录 `config/secrets.env` 提供密钥：

```text
AGENTIC_LLM_API_KEY=your-private-key
```

随后打开客户端：

```bash
agentic
```

- `/mode chat`：自然语言交流，读取接口资料但不执行任务。
- `/mode task`：模型规划并执行任务，展示步骤，根据执行记录回复。
- `/clear`：清空当前上下文和显示；任务记录与产物保留。
- `/exit`：退出；上下文保存在 `var/conversations/<id>/context.json`，下次可载入。

Enter 发送，Shift+Enter 换行，Ctrl+T 切换模式，Ctrl+O 展开步骤。Ctrl+C 或 `/stop` 停止当前对话，`/exit` 脱离但保留 Kernel 后台任务。上下文超出字符预算后压缩较早历史；压缩不会恢复或继续机器人动作。更多见[客户端说明](gitbook/zh/client/overview.md)。

## 多对话与任务调度

`/new 名称` 创建对话，`/sessions` 列表，`/switch 名称或ID` 切换，找不到时不会创建；`/delete [名称或ID]` 停止后删除会话，default 受保护。规划中补充输入会撤销旧草稿；执行中新输入默认追加，前序成功后重新规划。`/send parallel 内容` 提交独立任务，`/send replace 内容` 原子替换排队任务，`/send interrupt 内容` 停止后再执行。

每份脚本对应 Kernel 管理的 ACB 和 worker，AST 编译为带条件与依赖的图，App 的 SDK 操作运行时扩展。默认 FIFO，也可配置 fair 按对话公平轮转；独立资源可以并行，冲突资源成组互斥。未知物理停止状态会持久隔离资源，不会因取消 Python 调用便宣称硬件已停止。

```bash
agentic task list --json
agentic task show ACB_ID --json
agentic resource list --json
agentic task stop ACB_ID
```

[调度与停止](gitbook/zh/kernel-modules/scheduler.md) · [多对话客户端](gitbook/zh/client/overview.md)

## 从一句话到脚本

只生成、校验并保存脚本，不运行其中的 SDK 或 App：

```bash
agentic plan "拍一张照片，等待5秒，再拍一张"
```

任务脚本可以这样组合接口：

```python
async def main(sdk, apps):
    first = await sdk.robot.snapshot()
    delay = await sdk.system.sleep(5)
    second = await sdk.robot.snapshot()
    return {"first": first, "delay": delay, "second": second}
```

结果是类型化对象，用 `photo.image_path`、`plan.id` 等属性读取。也可用 `sdk.submit(领域调用)`、`sdk.wait(handle)` 和 `after=[handle]` 表达独立调用与依赖，是否并发由资源策略决定。没有公开的字符串式 `sdk.call` 接口。详见[SDK](gitbook/zh/sdk/overview.md)。

## 当前实现

| 能力 | 范围 |
| --- | --- |
| Robot SDK | 图像、点云、TF 变换、模型与反馈、FK/IK、绝对/相对机械臂计划、关节脉冲和夹爪控制 |
| System SDK | 主机信息、单调时钟等待 |
| LLM SDK | 对显式消息进行文字生成，不隐式读取图片或文件 |

### App 配置

App 的 `app.toml` 集中定义清单、`[config]` 默认值和 `[config_schema]` 校验规则。可选的部署文件 `config/apps/<app_id>.toml` 只填写差异，例如：

```toml
arm_duration_s = 4.0
```

未知字段、错误类型和超范围值会在 App 导入前拒绝。查看最终值与来源：

```bash
agentic app config pick_block
```

默认设置和配置规则不进入模型的 App 能力目录。详见[App Manifest](gitbook/zh/agentic-app/app-manifest.md)。

## ROS 与执行边界

ROS 通过显式 `ros.setup`、`ros.python` 和通信参数加载，不 source 用户交互式 shell 配置，不管理厂商 bringup。先保持运动关闭验证目录与只读能力，再单独验收动作。配置见[示例](config/agentic.example.toml)和 [ROS 接入](gitbook/zh/getting-started/ros.md)。

真实运动由 `robot.allow_motion` 与 `robot.require_motion_confirmation` 控制，默认禁止运动，开启后默认逐次确认。模型和脚本不能自行批准。规划/反馈/命令完成与业务成功分别记录，失败不自动重试或恢复。

生成脚本运行在独立进程中，并经受限 Python AST 校验；安装的 App 是受信任代码。此隔离不等于生产级安全沙箱，取消或超时也不保证撤回已发送的硬件命令。详见[执行边界](gitbook/zh/agentic-runtime/permissions-safety-audit.md)。

## 许可证

本项目采用 [Apache License 2.0](LICENSE)。

SDK、逻辑队列、请求类型与资源访问模式的关系见[统一设计](gitbook/zh/agentic-runtime/capability-design.md)。
