# Agentic OS

面向机器人的 Agent 客户端与调度内核。客户端提供中文 TUI、连续对话、上下文管理和对话/任务模式，通过 LLM 生成完整的 Python 任务脚本；脚本调用类型化 SDK 或开发者编写的 App。Kernel 以单次 SDK 调用为单位处理调度、资源互斥、运动许可、确认、超时及执行记录。

## 架构与目录

```text
Agentic_OS/
├── agentic/
│   ├── sdk/          公共接口、请求/结果类型、统一契约与校验
│   ├── protocol/     内部 JSON 编解码与认证通信
│   ├── kernel/       生命周期、任务、调度、资源、权限、事件及领域服务
│   ├── adapters/     ROS、模拟机器人和模型供应商接入
│   ├── execution/    脚本校验、隔离任务进程、App 加载和客户端管道
│   └── cli/          命令行入口
├── client/           TypeScript 终端客户端，复用 Pi TUI 组件
├── apps/             内置 App
├── skills/           SDK Skill 与 App Skill
├── config/           可公开的配置示例
├── deploy/           单目录安装、客户端构建与 SDK 生成工具
├── gitbook/          原项目 GitBook，含中英文页面和资源
└── .gitbook.yaml     GitBook 发布配置
```

公共 SDK 分为 `sdk.robot`、`sdk.llm` 和 `sdk.system`。接口契约统一定义于 [sdk/contracts.py](agentic/sdk/contracts.py)，各领域的 `client.py` 和 `types.py` 从该契约生成。SDK 不公开字符串式 `call` 接口。

Kernel 的模块分别负责组装、运行、通信入口、任务、能力目录、调度、资源、权限和事件。领域服务调用适配器，不经过公共 SDK 递归调度。机器人设备接入首先提供 ROS 2 后端；ROS 依赖只出现在适配器内。

## 安装

要求 Python 3.10 或更新版本。安装器下载并校验固定版本 Node 24.16.0，构建客户端，并将程序、运行时、配置及数据放入一个安装根目录。安装过程需要访问 Python/npm 软件源和 nodejs.org。

```bash
python deploy/install.py --root "$HOME/agentic_os"
"$HOME/agentic_os/bin/agentic" catalog
"$HOME/agentic_os/bin/agentic" call system.info
```

安装器只接受空目录，不覆盖现有部署。Windows 可指定 Windows 路径，入口为 `bin/agentic.cmd`。默认使用模拟后端，无需真实 ROS 或机器人。

部署目录包括 `bin/`、`.venv/`、`runtime/node/`、`client/`、`apps/`、`skills/`、`config/` 和 `var/`。任务脚本、结果、照片、上下文及日志进入 `var/`；安装清单为 `var/install.json`。安装器不修改系统服务和终端配置。

## 模型配置与客户端

模型使用兼容 Chat Completions 的接口，支持 SSE 流式响应。在部署目录的 `config/agentic.toml` 中设置 `llm.base_url`、`llm.model` 和 `llm.api_key_env`。密钥通过对应环境变量或 `config/secrets.env` 提供，不写入仓库。完整配置项见 [配置示例](config/agentic.example.toml)。

```bash
agentic chat
agentic ask "介绍当前可用能力" --mode chat
agentic ask "拍一张照片，等待5秒，再拍一张" --mode task --plan-only
```

以上 `agentic` 指安装目录中的入口；未加入 PATH 时使用完整路径。`agentic` 或 `agentic chat` 进入 TUI。`/chat` 切换对话模式，`/task` 切换任务模式，`/clear` 清空当前上下文，`/exit` 退出。Enter 发送，Shift+Enter 换行。上下文保存于 `var/context`，重新打开客户端可继续载入。

对话模式只交流；任务模式规划并执行。`--plan-only` 仅生成、校验和保存脚本，不运行脚本内的 SDK 或 App 调用。当前为单用户、单上下文，不提供多会话或运行中硬件打断。

## SDK 与 App

任务执行层向脚本提供 `sdk` 和 `apps`：

```python
async def main(sdk, apps):
    photo = await sdk.robot.snapshot()
    return photo
```

SDK 返回类型化结果，以属性读取，例如 `plan.id`、`photo.image_path`、`reply.content`。执行层自动将结果转换为 JSON，保留实际执行记录。

独立调用可显式提交并等待：

```python
async def main(sdk, apps):
    host = await sdk.submit(sdk.system.info())
    photo = await sdk.submit(sdk.robot.snapshot())
    return {"host": await sdk.wait(host), "photo": await sdk.wait(photo)}
```

`submit` 接受具体领域调用，返回绑定结果类型的 Operation 句柄；依赖通过 `after=[handle]` 指定。资源存在冲突时仍由 Kernel 串行处理。一个 Call 只能提交一次。

App 是可执行代码，可调用 SDK，不调用其他 App。Skill 是给模型的接口和任务知识，分为 SDK Skill 与 App Skill，两类均不嵌套 Skill。单个 App 无法完成任务时，由客户端脚本组合 App 与 SDK。

当前内置 App 为 `inspect_station` 和 `pick_block`。`pick_block` 在开头采集 RGB 图像和 XYZRGB 点云，完成颜色定位并预检查目标，然后按张开、接近、下降、闭合执行；没有自动抬升、放置或独立抓取成功判定。

## ROS 与执行边界

ROS 后端使用明确配置的 `ros.setup`、`ros.python` 和通信参数，不加载交互式 shell 配置，不自动启动厂商 bringup。实际可用接口以 `agentic catalog` 为准。

Robot SDK 提供图像、点云、坐标变换、关节反馈、机械臂运动学、短时计划、关节及夹爪控制。目标识别和抓取流程属于 App。当前原始脉冲控制适配器绑定厂商舵机接口，不把脉冲冒充通用角度单位；真实导航和底盘位移尚未接入。

真实动作受 `robot.allow_motion` 和 `robot.require_motion_confirmation` 控制。默认禁止运动，启用后默认逐次确认。规划与执行分离，执行前检查参考反馈、计划有效期及控制器冲突；失败不自动重试或恢复。采用目标加时长，由控制器插补，尚无碰撞、速度/加速度或末端直线路径规划。

生成脚本运行于独立进程，使用受限 Python 语法；安装的 App 仍是受信任代码。当前隔离不等于生产级安全沙箱。模拟通过、规划成功和命令完成都不等于实际任务已完成。

## 开发检查

```bash
python deploy/generate_sdk.py --check
npm ci --ignore-scripts --prefix client
npm test --prefix client
```

修改 SDK 契约后运行 `python deploy/generate_sdk.py` 更新生成的领域接口及类型。运行数据、私有配置、模型、备份、依赖目录及构建产物不进入源码仓库。

## GitBook 与许可证

[原 GitBook](gitbook/README.md) 及其发布配置、资源原样保留。GitBook 描述原版项目，包含 `AgentContext`/`ctx.*` 等旧接口；新版接口以本仓库的 SDK 契约、代码及 Skill 为准。

仓库沿用 [Apache License 2.0](LICENSE)。
