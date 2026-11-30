# 快速开始

下面首先使用默认模拟后端，不操作真实机器人。

## 1. 查询当前接口

```bash
agentic status
agentic catalog
agentic call system.info
agentic app-config pick_block
```

`status` 只查询已运行的 Kernel，尚未启动时可能返回 `kernel_unavailable`。`catalog` 会按需启动 Kernel，但不代表设备全部健康。`app-config` 不启动 Kernel、不导入 App 代码。

## 2. 配置模型并对话

按[模型配置](environment-variables.md)设置地址、模型及密钥后：

```bash
agentic
```

默认进入对话模式。可以询问“当前提供哪些 SDK？”。用 `/task` 切换任务模式，任务结束后由模型根据执行记录生成自然语言回复。

## 3. 只生成任务脚本

```bash
agentic ask "拍一张照片，等待5秒，再拍一张" --mode task --plan-only
```

此命令调用模型生成并校验脚本，保存记录，但不运行脚本中的 SDK 或 App。它不验证传感器、运动学或真实设备。

## 4. 使用模拟 App

```bash
agentic app inspect_station --args '{"station":"demo"}'
agentic app pick_block --args '{"color":"red","mode":"plan"}'
```

以上第二条执行 App 的感知和规划流程。`mode="plan"` 是 App 参数，与 CLI 的 `--plan-only` 不同；模拟后端只产生合成数据。真实 ROS 后端的同一 App 模式会实际读取相机及点云，但不运动。

## 下一步

[客户端](../client/overview.md) · [SDK](../sdk/overview.md) · [ROS 接入](ros.md)
