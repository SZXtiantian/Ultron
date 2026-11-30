# 配置与环境变量

## 配置文件

部署目录中的 `config/agentic.toml` 是主配置，源码中的 `config/agentic.example.toml` 是完整示例，不会自动成为用户配置。

| 分组 | 主要字段 | 作用 |
| --- | --- | --- |
| `client` | `default_mode`, `context_chars` | 初始模式、历史字符预算（默认 24000，非 token 上限） |
| `kernel` | `port`, `call_timeout`, `task_timeout` | 本地端口、回退调用期限、任务总期限 |
| `robot` | `backend`, `allow_motion`, `require_motion_confirmation` | mock/ros 后端、运动许可及逐次确认 |
| `llm` | `base_url`, `model`, `api_key_env`, `json_mode`, `timeout` | 模型供应商设置 |
| `ros` | `setup`, `python`, `domain_id`, `rmw`, `rgb_topic` | 显式 ROS 环境和图像话题 |
| `ros.robot` | `enabled`, `cloud_topic`, `base_frame`, `workspace`, `joint_pulse_limits` 等 | 当前厂商控制适配器、标定和硬件限制 |

内置 SDK 通常使用各接口的契约期限，不统一套用 `kernel.call_timeout`。`system.sleep` 默认调用期限为 `seconds+5`，仍受任务总期限约束。

## 模型与密钥

```toml
[llm]
base_url = "https://api.example.com/v1"
model = "your-model-id"
api_key_env = "AGENTIC_LLM_API_KEY"
json_mode = true
timeout = 60
```

接口应兼容 Chat Completions；客户端自然语言回复使用流式输出。任务规划在供应商支持时请求 JSON object 输出，仍会进行响应结构与脚本语法校验。

密钥优先从 `api_key_env` 指定的环境变量读取，然后从 `config/secrets.env` 读取同名条目：

```text
AGENTIC_LLM_API_KEY=your-private-key
```

此文件是简单 `NAME=value` 格式，不是需要 source 的 shell 脚本；不要加入 `export` 或依赖 shell 引号展开。不要提交真实密钥。部署后修改配置，重新打开客户端，并在没有任务时重启 Kernel，使两端读到一致设置。

## 路径选择

CLI 的 `--root PATH` 明确指定根目录；其次使用 `AGENTIC_HOME`；部署虚拟环境可识别其父目录；其他源码运行场景默认 `.runtime`。安装目录的 `bin/agentic` 自动绑定自己的根目录，推荐使用此入口。

App 默认值及覆盖配置见 [App Manifest](../agentic-app/app-manifest.md)。`var/install.json` 是安装器记录，不是用户配置。
