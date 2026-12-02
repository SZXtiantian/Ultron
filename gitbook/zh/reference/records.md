# 执行记录与产物

## 保存位置

| 路径（相对部署根目录） | 内容 |
| --- | --- |
| `var/conversations/<id>/context.json` | 当前对话摘要及用户/助手消息 |
| `var/tasks/<draft_id>/model.txt` | TUI/客户端规划模型返回的原始文本 |
| `var/tasks/<draft_id>/model.json` | 模型名、停止原因、usage、字符数及 JSON mode 元数据 |
| `var/tasks/<draft_id>/policy.py` | 保存的候选脚本 |
| `var/tasks/<draft_id>/validation.json` | prepared/rejected 和未执行状态 |
| `var/tasks/<task_id>/policy.py` | 实际任务脚本或 plan-only 保存脚本 |
| `var/tasks/<task_id>/request.txt` | 本轮请求（入口提供时） |
| `var/tasks/<task_id>/operations.json` | 操作状态、结果、错误与审批记录 |
| `var/tasks/<task_id>/result.json` | 整体任务报告 |
| `var/data/photos/<artifact_id>/` | 真实图像及采集元数据 |
| `var/data/apps/<app_id>/` | App 私有状态 |
| `var/log/` | Kernel 日志和操作事件 |
| `var/run/kernel.json` | 本机认证 endpoint，不是用户配置 |
| `var/install.json` | 安装版本、受管理扩展等安装元数据 |

不同入口和失败阶段生成的文件可能不同，不保证每个任务目录都有全部文件。规划草稿和执行任务可能使用不同 ID；照片和 App 状态也有各自 ID。

## LLM 收到什么执行记录

客户端将本轮请求和精简报告交给结果总结模型：`ok`、`mode`、`executed`、`task_id`、`error`、`result`，以及每个操作的 capability/state/error/result/审批 decision。不是把所有日志、源码或图片像素上传。

模型据此说明成功、失败、未执行、模拟及未验证部分。应只解释与当前任务有关的字段，不能把抓取验收要求套到普通移动/拍照上。模型总结不是新的设备检测。

`/clear` 清空上下文，不删除执行记录或产物。记录可能包含用户请求及设备数据，分享时自行检查内容；真实密钥不应写入这些文件。

## ACB 与事件

var/tasks/<acb_id>/acb.json 保存状态、进程 ID、静态图和运行时操作图；configurations.json 保存提交时的 App 设置快照。var/log/tasks.jsonl 是带全局序号的生命周期事件。var/data/resource_faults.json 持久保存资源隔离；重启不自动清除。每个对话还有独立的 meta.json、mode.txt 和 context.json。
