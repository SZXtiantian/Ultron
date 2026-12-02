# 调度、ACB 与资源

## 任务与调用

Kernel 接收一份完整脚本后创建一个 ACB，记录 conversation_id、request_id、源码哈希、图、进程、期限、状态和结果。多个对话可同时拥有活动 ACB。worker 由 Kernel 启动和回收，客户端退出默认脱离，不销毁后台任务。

脚本先进行 AST 校验，生成带源码位置、条件守卫、顺序和数据依赖的 IR/DAG。Kernel 检查节点激活和分支；App 区域内的 SDK 调用在运行时扩展为操作图。保留 Python await 顺序，不自动把普通顺序代码改成并行。显式 sdk.submit/after/wait 表达调用级并行与依赖。

## 策略

| 配置 | 行为 |
| --- | --- |
| scheduling="fifo" | 冲突请求按到达顺序取得资源；不冲突的操作仍可并行 |
| scheduling="fair" | 按对话等权轮转选择可运行请求，等待超过老化期限者优先 |

策略同时用于 worker 准入和 SDK 资源等待。没有物理动作时间片抢占，也不由模型设置优先级。默认最大 4 个 worker、64 个活动 ACB、每个 ACB 最多 512 个 SDK 操作；资源层限制每个 owner 的在途租约。

## 资源

资源由领域服务声明，成组取得，不先占一半再等待另一半。资源可配置容量，例如 llm 的并发槽；robot/mock 物理资源容量保持 1。真实机器人仍使用保守的 arm/gripper/camera/base 冲突集合，不能仅凭设备名不同认定可并行。VLA 尚未接入；将来须分别声明采集、推理和执行资源。

App 可在 app.toml 声明 resource_scopes，并通过 AppContext.scope 取得跨多次 SDK 的阶段租约。pick_block 的动作流程使用这一机制，防止其他任务在定位/动作之间抢占相关设备。普通 SDK 操作仍分别调度，执行前继续核验反馈。

## 状态与停止

```text
queued → running → finalizing → succeeded / failed
queued / running → cancelling → finalizing → cancelled / cleanup_failed
Kernel 重启时的未完成任务 → interrupted（不自动恢复）
```

queue_timeout 限制依赖与 worker 准入等待，task_timeout 限制脚本执行；单次操作另有期限。等待原因和节点状态独立记录。

停止先撤销新提交，再停止 worker 及其 Linux 进程组，取消后端调用并等待回收。模型规划/回复使用 Kernel 管理的独立传输进程，与 SDK llm 调用共享 llm 配额。关闭本地连接不保证供应商停止计费。

不能确认物理动作结束时，不声称硬件已经停止；有关资源持久隔离，阻止新冲突任务。当前没有通用硬件急停、自动回位或自动松爪。操作者核实停止后，可用 `agentic reset-resource NAME --verified-stopped` 清除隔离；后端仍持有资源时拒绝清除。

## 观察

```bash
agentic tasks --json
agentic task-status ACB_ID --json
agentic resources --json
agentic cancel ACB_ID
agentic stop-conversation CONVERSATION_ID
```

事件带全局序号及对话/ACB/操作身份，可按游标恢复；超出内存事件窗口时重新读取任务快照。终态 ACB 保留在磁盘，活动进程和凭据回收，不删除执行证据。
