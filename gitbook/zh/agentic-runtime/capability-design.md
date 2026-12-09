# SDK、队列与资源的统一设计

## 三个相互独立的维度

| 维度 | 回答的问题 | 权威定义 |
| --- | --- | --- |
| SDK / 契约 | 调用什么、输入和返回是什么、有什么副作用 | agentic/sdk/contracts.py；生成领域 client/types |
| 执行配置 | 请求进入哪个队列、属于哪类工作 | agentic/kernel/bindings.py 的显式 Profile |
| 资源策略 | 需要占用什么、允许何种访问和多少配额 | 可信领域服务创建 Capability 时声明 ResourceClaim |

namespace、队列、资源不强制一一对应。一个 namespace 可跨多个队列；不同队列可竞争同一设备；同队列可同时执行无资源冲突的调用。权限仍由契约 effect 与后端 motion 判定，不能从队列或请求类型推导授权。

本轮保留 sdk.robot、sdk.llm、sdk.memory、sdk.system 的现有方法名称。未来按 camera/arm/gripper/joints/base 对 Robot SDK 分组，或将 LLM 扩为 Model SDK，是独立的公开接口迁移；不由队列名称自动决定。没有实现的 VLA、导航、第三方工具、文件操作不出现在可调用能力目录中。

SDK 层不依赖 Kernel 的队列或资源实现。Kernel 组合输入/输出契约、显式 Profile、适配器资源策略，形成运行时 Capability；catalog 返回 queue、kind、resources、resource_claims、effect、motion、输入/输出等信息。每个内置 SDK 必须恰好有一份 Profile，不能依靠方法名前缀推断，也不能静默漏登记。

## 保留七个逻辑队列

| 队列 | 职责 | 当前状态 |
| --- | --- | --- |
| Model | LLM、VLM、VLA 等模型推理请求 | 只有 LLM；客户端回复/规划/压缩/总结与 SDK 调用共享队列 |
| Memory | 显式长期事实检索、写入、删除 | 已实现；不是 Session 上下文、RAM 或 ACB 状态 |
| Disembodied | 离身第三方工具 | 预留，未启用 |
| Storage | 面向 Agent/App 的公共文件与对象接口 | 预留；Kernel 内部日志、ACB 持久化和相片落盘不排入此队列 |
| Perception | 单次感知数据获取、坐标变换等 | 图像、点云、TF |
| Manipulation | 通用设备反馈、运动学、运动规划和直接控制 | 查询与命令通过 kind 区分，不能把整个队列视为运动 |
| Navigation | 导航目标与导航后端执行 | 预留；与直接底盘控制共享同一底盘资源 |

system.info/sleep 不占业务队列。停止、取消、审批、状态与内部持久化走内部管理路径，不是第八个业务队列。

## 请求类型与所有权

kind 包括 query、compute、plan、command、artifact、write、model、timer、internal。例如查询关节是 query，正/逆运动学为 compute，准备计划为 plan，下发机械臂指令为 command。Memory 写入是 write，并不是物理运动。

准入层统一使用 Request 描述：

```text
Request
  id
  owner: session_id / acb_id(可空) / source
  queue
  kind
  resources: ResourceClaim[]
```

SDK 请求的 id 为 Operation ID，owner 同时包含 Session 与 ACB。客户端模型请求的 owner 只有 Session，source 为 client_model，不人为创建 ACB。阶段租约、worker 准入属于内部请求。执行层仍分别保存 SDK Operation 和模型请求的结果，因为两者的结果、流式输出和期限不同。

队列槽位、每 Session 在途上限、每 kind 在途上限和资源容量同时约束执行。Manipulation 默认最多 4 个在途请求，其中 command 默认最多 1 个；查询/计算仅在资源允许时并行。用户显式配置的 max_inflight=1 仍作为总上限生效。请求类型只是配额维度，不新增业务队列。

## 资源与访问模式

ResourceClaim 包含 name、mode、units：

| mode | 语义 | 当前用途 |
| --- | --- | --- |
| exclusive | 与同资源的全部其他访问互斥，与配置的容量数值无关 | 物理设备、写事务、App 阶段租约 |
| shared | 多个读取者共享；不能与 exclusive/capacity 混用 | Memory 检索；每资源最多 64 个共享租约，仍受队列等限制 |
| capacity | 消耗 units 个配额；总量不能超过资源容量 | llm、worker；后续 GPU 等计算资源 |

每次请求对同一个资源只能声明一次。所有资源与队列配额一次性取得；不能先持有部分设备，再等待其他资源。大于配置容量的 capacity 请求立即拒绝，不无限等待。未配置资源的容量默认 1。内部 acquire 的字符串简写表示 capacity；Capability 的字符串声明规范化为 exclusive，实际元数据始终输出完整 Claim。

真实机器人资源已按接口细分：读取共享稳态锁，控制独占相应执行器；反馈和运动学服务各有容量固定 1 的 ROS 通道。共享读取不允许与改变该状态的运动并行。完整依赖与参数规则见[逐接口资源策略](../kernel-modules/robot-resources.md)。

App 阶段租约是显式 exclusive 占用。内部 SDK 可继承阶段已取得的资源；外部等待者不能阻挡持有阶段租约的子调用完成。资源即使被继承，也必须检查隔离状态。阶段租约不能被用来绕过请求类型、Session 或队列配额。

## 当前完整 SDK 映射

下表是内置契约与可信绑定的设计映射；实际能调用哪些方法，取决于部署后端的 catalog。各接口的实际声明见[逐接口资源策略](../kernel-modules/robot-resources.md)；mock 保持相同状态锁语义，不占用 ROS 通道。

| SDK | 队列 | kind | 契约 effect | 资源策略 |
| --- | --- | --- | --- | --- |
| `sdk.llm.chat` | model | model | model | llm：capacity |
| `sdk.memory.remember` | memory | write | write | memory.database：exclusive |
| `sdk.memory.search` | memory | query | read | memory.database：shared |
| `sdk.memory.forget` | memory | write | write | memory.database：exclusive |
| `sdk.robot.snapshot` | perception | artifact | artifact | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.point_cloud` | perception | artifact | artifact | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.transform_points` | perception | query | read | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.status` | manipulation | query | read | 无设备资源 |
| `sdk.robot.move` | manipulation | command | motion | mock.base：exclusive，仅 mock |
| `sdk.robot.plan_relative_move` | manipulation | plan | plan | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.execute_arm_plan` | manipulation | command | motion | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.model` | manipulation | query | read | 无设备资源 |
| `sdk.robot.get_joint_state` | manipulation | query | read | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.set_joint_pulses` | manipulation | command | motion | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.offset_joint_pulses` | manipulation | command | motion | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.gripper_state` | manipulation | query | read | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.set_gripper` | manipulation | command | motion | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.arm_pose` | manipulation | query | read | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.forward_kinematics` | manipulation | compute | read | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.inverse_kinematics` | manipulation | compute | plan | 见逐接口资源策略（按参数冻结） |
| `sdk.robot.plan_arm_move` | manipulation | plan | plan | 见逐接口资源策略（按参数冻结） |
| `sdk.system.info` | 内部路径 | query | read | 无设备资源 |
| `sdk.system.sleep` | 内部路径 | timer | wait | 无设备资源 |

## 调度流程

```mermaid
flowchart TD
    A[SDK 调用或客户端模型请求] --> B[契约、身份与权限检查]
    B --> C[审批和依赖满足]
    C --> D[形成可信 Request]
    D --> E[各队列 FIFO / Fair 选择可运行候选]
    E --> F[跨队列老化优先与等权轮转]
    F --> G[原子取得队列配额及全部资源]
    G --> H[调用后端]
    H --> I[校验结果、记录、释放资源]
    H --> J[物理完成不确定：先隔离后释放]
```

FIFO 选择最早的可运行请求，同时保持冲突资源的等待顺序；不让等待机械臂的查询阻塞完全不使用该资源的主机/模型信息查询。Fair 在队列内优先轮换到其他 Session。跨队列采用等权轮转，等待超过老化期限的可运行候选优先；不实现硬件时间片抢占。

为了使旧的独占写入或大配额请求最终能获得资源，已老化的冲突等待者会挡住新的请求，等待当前占用者结束。否则，即使加了“老化优先”，持续共享读取仍可能让写入者永远无法进入可运行状态。阶段租约子调用保留完成自身阶段的例外，避免死锁。

## 配置与观测

```toml
[kernel.queues.manipulation]
max_inflight = 4
max_pending = 128
per_session_pending = 32
per_session_inflight = 2
policy = "fair"

[kernel.queues.manipulation.kind_limits]
command = 1
query = 2
compute = 2

[kernel.resources]
llm = 2
```

max_inflight 是领域队列总上限；kind_limits 是该队列内某类请求的上限；per_session_inflight 约束同一 Session 的所有在途请求。后端资源仍可进一步限制并发。单独设置 kind_limits.query 不会移除默认 command=1；确需调整命令并发时必须显式设置。

resource list 显示资源访问模式、被哪些资源阻塞、每队列/Session/kind 的在途数，以及 admitted/completed/abandoned/rejected 和累计等待/租约持有时长。这些指标是当前 Kernel 进程内累计值；completed 表示租约正常回收，不证明业务或物理目标成功；abandoned 包括排队中取消/超时/失败。

Operation 和模型结果记录保留 queue_wait_s、running_s、cancellation_s。running_s 是开始运行到终态的时长，cancellation_s 是取消请求到清理结束的时长，两者可能重叠，不能相加。TUI 区分等待资源、队列空位、Session 配额和请求类型配额。

## 分阶段优化边界

1. 当前基础：显式 SDK 绑定、三种资源模式、统一准入所有权、两层仲裁、查询/命令配额、背压与观测。
2. 已实现物理资源细分：感知/状态读取共享稳态，控制独占目标执行器，反馈/FK 使用独立的串行通道；参数解析、阶段租约和隔离范围均有校验。只读实机验证不能替代动态运动验收。
3. 长作业：导航、持续模型执行等新增 Job 生命周期，短调用返回 Job 句柄；Job 负责长期控制权、取消确认和进度，终止前不释放控制租约。提交槽位与长期资源所有权分开，避免 worker/队列槽位长期被管理调用占用。
4. 数据流：适配器维护相机/雷达持续流，SDK 请求有界读取满足时间戳、新鲜度与坐标条件的数据；不把每帧排入任务调度，不在每次读取时重启设备。
5. VLA：采集、推理、校验、执行分别取得各自资源。若推理后释放过设备租约，执行前必须重新核验状态、场景与计划有效性。模型输出不能直接绕过机器人控制接口。

第 3–5 项是新能力的接入设计，当前未发布 Job、流订阅、真实导航或 VLA SDK，不生成只存在名字的可调用接口。
