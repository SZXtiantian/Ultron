# 命令行与交互指令

## 打开客户端

```bash
agentic
agentic chat --session "工作台" --mode task
agentic chat --plain
```

agentic 等同于 agentic chat。--root 指定部署目录，--json 输出结构化结果；可放在对应子命令后。--session 接受已存在的名称、完整 ID 或唯一 ID 前缀，不会创建会话。--mode chat/task 指定启动模式。

## 一次性输入

```bash
agentic ask "介绍当前能力"
agentic ask "执行明确的任务" --mode task
agentic plan "拍照，等待5秒，再拍照"
```

ask 默认对话模式；指定 task 才执行。plan 只生成、校验并保存脚本，不运行脚本中的 SDK/App。需要逐次动作确认时使用交互客户端；一次性 ask 会拒绝交互确认请求。

## 管理与开发命令

| 分组 | 命令 | 作用 |
| --- | --- | --- |
| 状态 | status | 查询已运行 Kernel |
| 内核 | kernel start / stop | 启动或停止空闲 Kernel |
| 会话 | session list / new [名称] | 列表、创建 |
| 会话 | session delete / stop 选择项 | 停止后删除，或只停止；default 不可删除 |
| 任务 | task list [--session 选择项] | 查看任务 |
| 任务 | task show / stop ID | 查询、请求取消，支持唯一 ID 前缀 |
| 资源 | resource list | 占用、等待及隔离 |
| 资源 | resource reset 名称 --verified-stopped | 操作者核实设备停止后清除隔离 |
| SDK | sdk list / call 能力 --args '{}' | 能力目录、无 LLM 的直接调用 |
| App | app list / run 名称 --args '{}' | 应用目录、无 LLM 的直接运行 |
| App | app config 名称 | 有效设置及来源，不导入 App 或启动 Kernel |
| 脚本 | run 文件.py [--plan-only] | 校验与运行脚本 |
| 初始化 | init | 初始化根目录，不是完整安装 |

sdk call、app run、run 的 --plan-only 均只准备脚本。App 自己的 mode="plan" 则会运行 App，可能真实读取传感器，两者不同。

```bash
agentic session new "工作台"
agentic session list
agentic sdk call system.info
agentic app config pick_block
agentic task list --json
agentic --help
agentic session --help
```

## TUI 与普通行输入：同一套指令

| 指令 | 作用 |
| --- | --- |
| /help | 指令帮助 |
| /mode [chat或task] | 查询/切换模式 |
| /new [名称] | 创建并切换会话；空名称自动生成唯一名称 |
| /sessions | 显示短 ID、名称、当前会话标记，没有列表序号 |
| /switch 名称或ID | 切换；不存在或有歧义时报错，不会创建 |
| /delete [名称或ID] | 停止后删除；省略为当前会话，删除当前后回到 default |
| /tasks [ID] | 列表或详情，仅当前会话 |
| /stop [ID] | 省略停止当前会话全部规划和任务；有 ID 时请求取消单个任务 |
| /send parallel或after或replace或interrupt 内容 | 明确指定插入方式 |
| /clear | 清空当前上下文，保留任务记录和照片 |
| /exit | 脱离客户端，后台任务继续 |

普通输入在规划时补充原要求，执行时默认追加；/send parallel 为独立任务，after 为后续，replace 仅替换草稿或排队任务，interrupt 为停止后再处理。

Enter 发送，Shift+Enter 换行；Ctrl+T 切换模式，Ctrl+O 展开步骤，Ctrl+C 停止当前会话。YES/NO 只对当前动作确认有效。停止不是硬件急停，未知完成状态会隔离资源。

## 删除边界

删除只移除该会话元数据、模式和上下文；任务、照片、安装配置保留。default 不可删除，用 /clear 清空。删除后旧客户端再保存该 ID 会报错，不会恢复被删目录。名称优先按完整 ID、唯一名称、唯一 ID 前缀解析；名称重复或前缀有歧义必须提供完整 ID。
