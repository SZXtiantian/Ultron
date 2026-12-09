# 调度、队列、ACB 与资源

## 任务与调用

一份完整任务脚本进入 Kernel 后对应一个 ACB，记录 Session、源码、AST/IR/DAG、进程、期限和结果。每次 SDK 调用对应一个 Operation。保留普通 await 的顺序；显式 sdk.submit/after/wait 表达独立调用和依赖。客户端回复、规划、压缩与总结也经过 Model 队列，归属 Session/model request，不创建虚假的任务 ACB。

## 七类逻辑队列

| 队列 | 职责 | 默认在途上限 | 当前状态 |
| --- | --- | --- | --- |
| Model | LLM/VLM/VLA 推理 | 2 | 接入 LLM；VLM/VLA 尚未实现 |
| Memory | 显式长期事实检索、写入与删除 | 4 | sdk.memory；词面检索，非语义检索 |
| Disembodied | 离身第三方工具 | 4 | 预留，未启用 |
| Storage | 公共文件/对象操作 | 4 | 预留，未启用；内部持久化不经过此队列 |
| Perception | 相机、点云与坐标变换 | 2 | 对应 robot 感知接口 |
| Manipulation | 机械臂、夹爪、关节、底盘直接控制及反馈/运动学 | 4（command 默认 1） | 对应 robot 其他接口；入此队列不代表一定运动 |
| Navigation | 导航目标与导航后端执行 | 1 | 预留，未启用 |

system.info、system.sleep 属于内部主机/定时操作，不占 Model 等业务队列。取消、停止、审批、状态查询与资源回收走管理通路，不排在被停止的任务之后。

能力的 queue 由可信领域服务登记，不由模型或脚本选择。没有登记的 SDK 不能因队列存在而被调用。

## 准入与资源

Operation 通过身份、契约、权限、审批与依赖检查之后，才进入可运行队列。Admission 负责候选排序，同时检查队列槽位和全局资源容量，一次性取得全部需要的资源；Resources 只负责容量、阶段租约与隔离。

同一队列可并发不同后端；不同队列也可能竞争底盘或 GPU。资源容量默认 1，队列在途上限不是实际后端并发承诺。例如 Model 上限 2，但 llm 资源未配置时容量为 1。robot/mock 设备容量保持 1。当前真实机器人使用逐接口声明：共享稳态、独占控制、串口与运动学后端容量配额；具体资源由校验后的业务参数解析，不由模型选择。

App 可声明 resource_scopes，持有跨 SDK 调用的阶段租约。该阶段内部调用可复用其租约；等待这个租约的外部请求不能挡住阶段内部调用，否则会产生死锁。阶段内也检查资源隔离。组合服务不能占着资源等待再次取得同一资源的子请求。

## 策略和配置

kernel.scheduling 支持 fifo/fair，作为各队列默认策略，也用于 worker 准入。fifo 候选不会越过更早的资源冲突请求；混用 fair 时，fair 候选仍可按轮换规则先行；无冲突队列可继续执行。fair 优先选择与上一次不同 Session 的可运行请求，等待超过 5 秒的候选优先，属于公平轮换加老化，不是严格加权轮转。没有物理动作时间片抢占。

```toml
[kernel]
scheduling = "fifo"
queue_timeout = 300
max_workers = 4
max_tasks = 64

[kernel.queues.model]
policy = "fair"
max_inflight = 2
max_pending = 128
per_session_pending = 32

[kernel.resources]
llm = 2
```

七个队列均可设置同样的选项（另可设 per_session_inflight 与 kind_limits），未知队列、选项或非法值会被拒绝。待处理上限是就绪等待请求数；单 Session 上限覆盖同一 Session 的多个 ACB/模型请求。队列满返回 queue_full，不自动重试。最大 64 个活动 ACB、每 ACB 512 个 Operation，另有客户端模型请求上限。最终并发取所有相关限制的交集。

审批与依赖等待不占队列槽位。queue_timeout 限制可运行操作和模型请求的排队等待，也限制 ACB 的前序/worker 准入等待；单次调用执行期限从实际开始执行计时。task_timeout 独立限制脚本总执行时间。

## 停止和记录

停止撤销新提交，取消 worker、后端操作及本地模型传输进程并等待回收。本地模型传输停止不保证上游停止计费。物理完成状态未知时，先隔离资源再释放租约，拒绝新的冲突调用。没有通用硬件急停、自动回位或自动松爪。Kernel 重启只标记 interrupted，不恢复执行。

```bash
agentic task list --json
agentic task show ACB_ID --json
agentic resource list --json
agentic task stop ACB_ID
agentic session stop SESSION_ID
```

resource list 返回七个队列的 enabled、策略、容量、running/pending、全局资源占用与隔离。Operation 保存 queue、ready_at、started_at、queue_wait_s 和 waiting_reason；等待原因包括 approval、dependencies、queue_capacity、resources、queue_policy。ACB 的 operation_graph 也带队列信息。模型请求记录在 var/log/models.jsonl，记录目的、Session、提示词哈希和时间，不在该日志写入提示词正文或密钥。

操作者确认物理停止后才能使用 agentic resource reset NAME --verified-stopped；后端仍占用时拒绝清除隔离。

请求类型、资源访问模式、两层仲裁和长作业/数据流的后续边界见[统一设计](../agentic-runtime/capability-design.md)。

逐接口声明、参数解析、隔离范围与 Python 3.10 取消兼容规则见[Robot SDK 资源策略](robot-resources.md)。
