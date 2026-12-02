# 命令行

全局参数：`--root PATH` 指定根目录，`--json` 输出结构化结果。`agentic` 默认进入 `chat`。App/SDK 的 `--args` 是 JSON 对象。

| 命令 | 用途 |
| --- | --- |
| `agentic init` | 初始化当前根目录，已有配置不覆盖；不安装完整 Node 客户端 |
| `agentic status` | 查询已运行 Kernel 的健康响应 |
| `agentic kernel start` | 启动或连接 Kernel |
| `agentic kernel stop` | 停止 Kernel；只应在任务空闲时手动使用 |
| `agentic catalog` | 查看当前登记的 SDK 能力，必要时启动 Kernel |
| `agentic call <capability> --args '{}'` | 不经 LLM 规划，提交一个 SDK 能力 |
| `agentic app <app_id> --args '{}'` | 不经 LLM 规划，运行指定 App |
| `agentic app-config <app_id>` | 查看最终 App 配置和来源，不启动 Kernel |
| `agentic ask "文字" --mode chat` | 单次自然语言对话 |
| `agentic ask "文字" --mode task` | 单次模型规划与任务执行 |
| `agentic run policy.py` | 校验并运行本地任务脚本 |
| `agentic chat` | 连续交互 TUI |
| `agentic chat --plain` | 普通行输入模式 |

`call`、`app`、`ask`、`run` 支持 `--plan-only`。对于 `ask`，应与 `--mode task` 配合；对话模式本来就不执行任务。单次 `ask` 没有交互式动作确认，会拒绝要求确认的运动；需要确认时使用连续客户端，不要为了绕过提示而关闭确认策略。

```bash
agentic --help
agentic app --help
agentic call system.sleep --args '{"seconds":1}'
agentic app-config pick_block --json
agentic run policy.py --plan-only
```

CLI 的 `call robot.snapshot` 是面向用户的命令形式；脚本中的公共接口是 `sdk.robot.snapshot()`，没有 `sdk.call("robot.snapshot")`。

## 多任务管理

```bash
agentic tasks --json
agentic task-status ACB_ID --json
agentic cancel ACB_ID
agentic stop-conversation CONVERSATION_ID
agentic resources --json
agentic reset-resource NAME --verified-stopped
```

最后一条仅用于操作者已独立核实设备停止之后；仍被后端持有的资源拒绝释放。TUI 中 Ctrl+C 停止当前对话，/exit 脱离但不停止后台任务。
