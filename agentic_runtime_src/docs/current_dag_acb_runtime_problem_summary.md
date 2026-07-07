# 当前 DAG / ACB / Runtime 调度问题梳理

日期：2026-07-07

仓库：`/home/ubuntu/Agentic_OS_ROS_publish`

## 一句话结论

当前系统已经有 `TaskGraph`、`TaskNode`、ACB、ReadyQueue、ResourceArbiter、KernelService、Runtime skill、ROS2 bridge 这些部件，但它们现在更像是“能跑 Runtime skill DAG 的调度框架”。

它还没有完整证明或实现下面这条目标链路：

```text
用户自然语言
  -> LLM planner 理解并拆解任务
  -> 分配给多个 Agent
  -> 每个 Agent 生成自己的 local plan/local DAG
  -> global DAG 融合多个 Agent 子图
  -> 调度器做动态插入、重排、抢占、资源仲裁
  -> Runtime safety/audit/syscall
  -> ROS2 bridge
  -> 真实机器人
```

目前更接近：

```text
用户自然语言
  -> deterministic compiler / 少量规则
  -> 直接生成 Runtime skill 级 TaskGraph
  -> scheduler 逐节点调度
  -> Runtime skill / ROS2 bridge
```

## 当前实际链路

以此前新调度器测试为例，实际入口是：

```text
EnvironmentAwareDAGScheduler.submit_goal(...)
```

代码位置：

```text
agentic_runtime_src/agentic_os/kernel/scheduler/service.py
```

实际链路大致是：

```text
submit_goal(goal, agent_id, app_id, session_id)
  -> TaskGraphPlanner.generate_task_graph(...)
    -> compile_deterministic_task_graph(...)
      -> TaskGraph / TaskNode / edges
  -> submit_graph(graph)
    -> AdmissionController.admit(...)
    -> GoalFusionEngine.find_opportunities(...)
    -> TaskGraphStore.add_graph(...)
    -> refresh_ready_nodes(...)
  -> tick(...)
    -> ReadyQueue.pop(...)
    -> ResourceArbiter.acquire(...)
    -> CapabilityDispatchAdapter.dispatch(...)
    -> KernelService.execute_request(...)
    -> Runtime skill / robot capability
    -> ROS2 bridge
```

也就是说，当前 DAG 主要管的是：

```text
Runtime skill / capability 级节点的依赖、资源、dispatch、syscall、audit
```

而不是完整地管：

```text
LLM planner 输出的高层 Agent task
Agent 内部 local plan
Agent local DAG 到 global DAG 的融合
```

## 当前 DAG 管的到底是哪一层

当前 `TaskGraph` 节点大多长这样：

```text
robot.get_state
world.resolve_place
robot.navigate_to
robot.inspect_area
arm.move_camera_pose
perception.capture_photo
manipulation.pick_color_block
report.say
```

这些是 Runtime skill / capability 级节点。

所以当前 DAG 管的是：

| 当前 DAG 管理对象 | 说明 |
| --- | --- |
| `TaskNode.capability` | 要执行的 Runtime skill/capability |
| `TaskNode.params` | skill 参数，例如 `{"place": "工位3"}` |
| `TaskNode.required_permissions` | Runtime 权限，例如 `robot.move` |
| `TaskNode.resources` | 调度器资源，例如 `base`、`camera`、`arm` |
| `TaskNode.safety_constraints` | 安全条件，例如 `require_localized` |
| `TypedEdge` | 节点依赖关系 |
| `ReadyQueue` | 哪些节点可以调度 |
| `ResourceArbiter` | lease 申请、冲突、释放 |
| `CapabilityDispatchAdapter` | TaskNode 转成 KernelQuery |
| `KernelService.execute_request` | 生成 syscall 并进入 Runtime 执行 |

当前 DAG 还没有清楚管好：

| 目标对象 | 当前问题 |
| --- | --- |
| LLM planner 输出的高层任务 | 多数测试没有真实 LLM planner 参与 |
| Agent 级任务 | 没有稳定的 AgentTask / AgentSubGoal 抽象 |
| Agent local DAG | App 内部 workflow 没有作为 local DAG 注册给 scheduler |
| 多 Agent 子图融合 | 只有很窄的 deterministic global envelope |
| 动态新增 prompt | 没有证明 live graph splice/reorder/preemption |
| 抢占/重排 | 线性 case 测不出来 |

## ACB 当前作用

ACB 是 `AgentControlBlock`。

代码位置：

```text
agentic_runtime_src/agentic_os/kernel/agent/models.py
agentic_runtime_src/agentic_os/kernel/agent/lifecycle.py
agentic_runtime_src/agentic_os/kernel/agent/table.py
agentic_runtime_src/agentic_os/kernel/agent/cleanup.py
```

当前 ACB 主要体现为：

| 作用 | 当前体现 |
| --- | --- |
| Agent 身份 | `agent_id`、`app_id`、`session_id`、`agent_name` |
| 生命周期 | create/start/fail/stop/reap 等状态 |
| DAG node 归属 | `TaskNode.agent_id/app_id/session_id` |
| syscall 归属 | syscall 绑定到 agent，audit 能追溯 |
| resource lease 归属 | `ResourceLease.holder_agent_id` |
| cleanup | agent 结束时释放资源、取消/hold syscall |

当前 ACB 没有充分体现：

| 缺失能力 | 说明 |
| --- | --- |
| Agent local DAG 状态 | ACB 不持有 Agent 内部 plan/DAG |
| Agent 当前子任务进度 | 只有 syscall/resource 粗粒度归属 |
| Agent-level checkpoint | 没有和 local DAG/progress 深度绑定 |
| Agent-level preemption policy | preemption 多在 node/syscall 层，不是完整 Agent 执行上下文 |
| Agent 间协商 | 没有明确协议说明一个 Agent 如何暴露可插入/可暂停点 |

所以当前 ACB 更像：

```text
Agent 身份 + 生命周期 + syscall/resource/audit 归属表
```

还不像完整的：

```text
Agent 进程控制块 + 本地执行上下文 + 本地 DAG 状态 + 可抢占检查点
```

## 运行时对应关系

### 核心对象对应关系

| 概念 | 当前对象/字段 | 代码位置 | 说明 |
| --- | --- | --- | --- |
| 用户目标 | `goal: str` | `scheduler/service.py::submit_goal` | 自然语言原文 |
| Agent 控制块 | `AgentControlBlock` | `kernel/agent/models.py` | agent 身份和生命周期 |
| Agent 表 | `AgentTable` | `kernel/agent/table.py` | 存储 ACB |
| Agent 生命周期 | `AgentLifecycleManager` | `kernel/agent/lifecycle.py` | create/start/fail/cleanup |
| 全局任务图 | `TaskGraph` | `kernel/scheduler/task_graph.py` | DAG 容器 |
| 任务节点 | `TaskNode` | `kernel/scheduler/task_node.py` | 单个调度节点 |
| DAG 边 | `TypedEdge` | `kernel/scheduler/task_graph.py` | 节点依赖 |
| 图存储 | `TaskGraphStore` | `kernel/scheduler/graph_store.py` | graph/node 状态和 revision |
| 准入检查 | `AdmissionController` | `kernel/scheduler/admission.py` | schema、identity、capability、forbidden ROS 调用 |
| ready 队列 | `ReadyQueue` | `kernel/scheduler/ready_queue.py` | 可调度节点优先级队列 |
| 资源请求 | `ResourceRequest` | `kernel/scheduler/resources.py` | node 需要的资源 |
| 资源租约 | `ResourceLease` | `kernel/scheduler/resources.py` | 已获得的资源 |
| 资源仲裁 | `ResourceArbiter` | `kernel/scheduler/resource_arbiter.py` | lease 申请、冲突、释放 |
| dispatch 适配 | `CapabilityDispatchAdapter` | `kernel/scheduler/dispatch.py` | TaskNode -> KernelQuery |
| syscall | `KernelSyscall` | `kernel/system_call/models.py` | Runtime 调用记录 |
| syscall 执行 | `SyscallExecutor` | `kernel/system_call/executor.py` | 队列和 handler 执行 |
| Runtime 服务 | `KernelService` | `agentic_runtime/kernel_service/app.py` | execute_request 入口 |
| Skill 执行 | `SkillExecutor` | `agentic_runtime/skill_executor/executor.py` | Runtime skill 执行 |
| 能力注册 | `CapabilityRegistry` | `kernel/capability/registry.py` | 从 SKILL.md 读取 capability contract |
| ROS bridge client | `Ros2CliBridgeClient` | `agentic_runtime/ros_bridge_client/cli_client.py` | Runtime 到 ROS2 bridge 的客户端 |
| ROS2 bridge 节点 | `*_bridge_node.py` | `/home/ubuntu/agentic_ws/ros2_bridge_src/*` | 唯一允许 `rclpy` 的 AgenticOS bridge 层 |

### ID 对应关系

| ID | 生成/来源 | 出现位置 | 用途 |
| --- | --- | --- | --- |
| `agent_id` | `AgentLifecycleManager.create_agent` | ACB、TaskNode、audit、syscall metadata、lease | 标识哪个 Agent |
| `app_id` | App manifest / route result | ACB、TaskGraph、TaskNode、audit | 标识哪个 App |
| `session_id` | Runtime session / create_agent 参数 | ACB、TaskGraph、TaskNode、audit | 一次会话边界 |
| `user_goal_id` | scheduler `submit_goal` | TaskGraph、TaskNode | 用户目标 id |
| `task_graph_id` | TaskGraph.create | graph、node、audit | DAG id |
| `node_id` | TaskNode.create | node、edge、audit、lease | DAG 节点 id |
| `edge_id` | TypedEdge | graph edges | DAG 依赖边 id |
| `lease_id` | ResourceArbiter | ResourceLease、TaskNode.resource_lease_ids、audit | 资源租约 |
| `syscall_id` | KernelService/SyscallExecutor | TaskNode.syscall_id、audit、recent_syscalls | Runtime 调用 |
| `audit_id` | AuditLogger | audit JSONL、skill result | 审计记录 |
| `global_envelope_id` | scheduler global envelope | node metadata、audit | multi-app global DAG 粘合 id |
| `fusion_plan_id` | GoalFusionEngine | submit_graph metadata/audit | graph fusion 计划 id |

### 当前执行链路中的字段流转

```text
ACB.agent_id/app_id/session_id
  -> TaskGraph.agent_id/app_id/session_id
  -> TaskNode.agent_id/app_id/session_id
  -> Admission identity check
  -> ReadyQueue entry node_id
  -> ResourceLease.holder_agent_id + holder_node_id
  -> CapabilityDispatchAdapter metadata
  -> KernelQuery.metadata
  -> KernelSyscall
  -> Runtime audit
  -> ROS2 bridge request/action
```

### 当前 Runtime skill 对 bridge 的对应关系

| Runtime capability | Bridge 接口 | Bridge 节点 | 底层后端 |
| --- | --- | --- | --- |
| `world.resolve_place` | `/agentic/world/resolve_place` service | `world_model_node.py` | places YAML |
| `robot.get_state` | `/agentic/robot/get_state` service | `state_bridge_node.py` | AMCL/TF/bridge readiness |
| `robot.navigate_to` | `/agentic/robot/navigate_to_place` action | `navigation_bridge_node.py` | Nav2 `/navigate_to_pose` |
| `robot.inspect_area` | `/agentic/perception/inspect_area` service | `inspection_bridge_node.py` | camera topic / inspection logic |
| `perception.capture_photo` | `/agentic/perception/capture_photo` service | `inspection_bridge_node.py` | camera topic |
| `perception.detect_color_block` | `/agentic/perception/detect_color_block` service | inspection/perception bridge path | camera/perception backend |
| `perception.center_color_block` | `/agentic/perception/center_color_block` service | `inspection_bridge_node.py` | camera + arm alignment |
| `manipulation.pick_color_block` | `/agentic/manipulation/pick_color_block` action | `manipulation_bridge_node.py` | arm/gripper/manipulation backend |
| `gripper.set` | `/agentic/gripper/set` service | `manipulation_bridge_node.py` | servo controller |
| `arm.move_named` | `/agentic/arm/move_named` action | `manipulation_bridge_node.py` | action group / servo controller |
| `arm.move_camera_pose` | `/agentic/arm/move_camera_pose` action | `manipulation_bridge_node.py` | servo controller |

## 主要问题清单

### P0：测试没有证明 LLM planner 拆任务

现状：

- 多数测试走 `compile_deterministic_task_graph(...)`
- 规则根据关键词生成 DAG
- LLM fallback 只有 deterministic compiler 返回 `None` 时才可能调用

问题：

```text
没有证明 LLM planner 从用户 prompt 拆成多个 Agent 子任务。
```

影响：

```text
不能宣称“自然语言 -> 多 Agent task planning -> DAG”的完整链路已验证。
```

需要补：

- 明确 LLM planner 输出 schema
- 保留 planner syscall/audit
- 保存 planner 输入、输出、validation、coverage
- 测试 prompt 必须能证明 planner 生成多个 agent task

### P0：Global DAG 和 Agent Local DAG 边界混乱

现状：

- scheduler 直接生成 Runtime skill 级节点
- Agent 自己的 app skill/workflow 没有作为 local DAG 接入

问题：

```text
Global scheduler 在替 Agent 编排内部步骤，但又没有正式定义这个边界。
```

影响：

- Agent 自治性没有体现
- Global DAG 过细时会吞掉 App 业务逻辑
- Global DAG 过粗时又看不到资源和安全节点

需要补：

- 定义 `AgentTask` / `AgentSubGoal`
- 定义 Agent local plan/local DAG 输出协议
- 定义哪些 local nodes 要提升到 global DAG

### P0：动态新增 goal 没有被证明

现状：

- 前面 case 都是一次性 submit 一个 goal
- 没有在 graph 运行中 10 秒后注入第二个 prompt

问题：

```text
没有证明 live scheduler 能把新 goal splice 到已有 DAG。
```

需要补：

- 同一个 RuntimeServer
- 同一个 scheduler 实例
- 第一个 graph 未结束时第二次 `submit_goal(...)`
- 记录 before_injection / after_injection / final DAG

### P0：抢占和重排没有被证明

现状：

- 测试 DAG 基本线性
- 每个 tick 通常只有一个 ready node
- 没有资源冲突或多个候选节点

问题：

```text
没有多个 ready node，就测不出 reorder。
没有 running cancellable node 或资源冲突，就测不出 preemption。
```

需要补：

- 构造非线性 DAG
- 同时 ready 多个 station 分支
- 10 秒后插入高优先级 pick goal
- 记录 ready queue 顺序变化
- 如果触发 preemption，记录 requested/accepted/rejected

### P1：ACB 作用偏弱

现状：

- ACB 主要用于身份、生命周期、syscall/resource 归属
- 不持有 Agent local DAG/progress/checkpoint

问题：

```text
ACB 还不像完整的 Agent Control Block。
```

需要补：

- ACB 当前 goal/local plan id
- ACB local DAG snapshot
- ACB progress/checkpoint
- ACB preempt policy
- ACB blocked/waiting resource reason
- ACB parent/child agent relationship audit

### P1：Case 设计太线性

现状：

```text
n1 -> I1 -> n2 -> I2 -> ... -> nh
```

问题：

这种 DAG 只能证明顺序执行，不能证明 scheduler 的核心能力。

更好的形状：

```text
start -> n1 -> I1 -> join -> nh
start -> n2 -> I2 -> join -> nh
start -> n3 -> I3 -> join -> nh
start -> n4 -> I4 -> join -> nh
start -> n5 -> I5 -> join -> nh
start -> n6 -> I6 -> join -> nh
```

然后动态插入：

```text
n1/I1 附近
  -> detect_red_block
  -> center_red_block
  -> pick_red_block
  -> verify_held
  -> resume_patrol
```

### P1：单节点 app skill 会隐藏 DAG

现状：

`lab_workstation.inspect` 可以作为 app skill 存在。

问题：

如果 scheduler 只看到：

```text
lab_workstation.inspect
```

就看不到：

```text
resolve_工位1
navigate_工位1
inspect_工位1
...
```

需要补：

- app skill 可以生成 local DAG
- local DAG 关键节点注册到 global DAG
- 或者测试明确要求 station-level DAG，不允许黑盒单节点通过

### P1：多 Agent global envelope 太窄

现状：

- 只针对 inspection + photo 做了很窄的 global envelope
- secondary ACB 固定是 `robot_photographer_agent`

问题：

不能覆盖：

```text
lab_workstation_inspection_agent + color_block_grasper_agent
```

需要补：

- planner 输出 agents 列表
- scheduler 根据 planner 输出创建 secondary ACB
- global envelope 支持任意 app segment
- admission 支持多 segment/cross-edge

### P2：资源语义还不够细

现状：

资源常见是：

```text
base, camera, arm, gripper
```

问题：

- `camera` 同时被 inspect、capture、detect、verify 使用
- `arm` 同时被 center/pick/home 使用
- 需要区分 shared/exclusive、可抢占/不可抢占、持有时长、恢复动作

需要补：

- station inspection camera lease policy
- manipulation camera+arm+gripper compound lease
- resource wait reason
- priority inheritance 证据

### P2：报告/trace 可读性不足

现状：

trace JSON 很大，人工难读。

需要补：

- 自动生成 Mermaid DAG
- 自动生成 DOT
- 自动生成节点表
- 自动生成 tick timeline
- 自动生成 ACB/syscall/lease/audit 对照表

## 当前与理想架构差异

### 当前

```text
User prompt
  -> route_user_text / deterministic compiler
  -> Runtime skill TaskGraph
  -> scheduler tick
  -> KernelService.execute_request
  -> Runtime skill
  -> ROS2 bridge
```

### 理想

```text
User prompt
  -> LLM planner
    -> AgentTask graph:
       - patrol lab station 1-6 -> lab_workstation_inspection_agent
       - pick red block near station 1 -> color_block_grasper_agent
    -> global constraints:
       - pick after station 1 reached
       - pick before leaving station 1 if possible
       - resume patrol after pick
  -> ACB creation / agent lifecycle
  -> each Agent returns local plan/local DAG
  -> scheduler fuses local DAG into global DAG
  -> resource-aware ready queue / reorder / preemption
  -> Runtime safety/audit/syscall
  -> bridge/hardware
```

## 建议修复顺序

### 第一步：定义 planner 输出 schema

新增或明确 schema：

```text
PlannedAgentTask:
  task_id
  app_id
  objective
  target_place
  priority
  dependencies
  required_resources
  safety_class
  preempt_policy
  expected_outputs
```

### 第二步：定义 Agent local DAG contract

Agent 收到 `PlannedAgentTask` 后返回：

```text
AgentLocalPlan:
  agent_id
  task_id
  local_nodes
  local_edges
  resource_claims
  preemption_points
  produced_facts
```

### 第三步：global DAG fusion

Global scheduler 做：

```text
AgentTask graph + AgentLocalPlan
  -> Global DAG
  -> cross-agent edges
  -> resource constraints
  -> ready queue
```

### 第四步：扩展 ACB

ACB 增加：

```text
current_goal_ids
local_plan_ids
local_node_status
progress_facts
checkpoint_refs
blocked_resources
preempt_policy
parent/child relationship
```

### 第五步：设计非线性测试

推荐测试：

```text
Prompt 1:
我要巡检实验室1-6号工位

Prompt 2 at T+10s:
巡检的时候优先把1号工位附近的红色方块夹起来，夹完继续巡检并最后回家
```

但 DAG 不能是死链：

```text
n1 -> I1 -> n2 -> I2 -> ...
```

应当能产生多个 station branch 或至少多个 ready candidate，以证明 reorder。

## 下一份测试计划应要求的证据

每次测试必须输出以下对应表：

### Prompt -> Planner -> AgentTask

| prompt | planner syscall | planned task id | assigned app | dependencies |
| --- | --- | --- | --- | --- |

### AgentTask -> ACB

| task id | app id | agent id | session id | ACB status |
| --- | --- | --- | --- | --- |

### ACB -> Local DAG

| agent id | local plan id | local node | capability | resources |
| --- | --- | --- | --- | --- |

### Local DAG -> Global DAG

| local node | global node id | graph id | cross edges |
| --- | --- | --- | --- |

### Global DAG -> Runtime

| global node | syscall id | queue | lease id | audit id | bridge |
| --- | --- | --- | --- | --- | --- |

### Reorder / Preemption

| time | before ready queue | event | after ready queue | preemption result |
| --- | --- | --- | --- | --- |

## 总结

当前系统不是完全没有 DAG/ACB；它们已经能串起 Runtime skill 级调度。

但当前主要问题是：

```text
DAG 层级不清；
ACB 承载信息不足；
LLM planner 没被真实证明；
Agent local plan 没接入 global scheduler；
动态新增 goal、重排、抢占没有被有效测试。
```

下一步不要急着跑硬件。应该先补：

```text
planner schema
AgentTask abstraction
Agent local DAG contract
ACB 扩展字段
global DAG fusion/splice 规则
非线性动态测试 runner
```

然后再跑真实机器人测试。否则还会出现“动作跑了，但核心调度问题没有证明”的情况。
