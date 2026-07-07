# Codex 测试任务：新调度器双 Agent 真实测试

## 目标

测试新的调度器在真实 AgenticOS/ROS2/机器人链路下，是否能正确调度这两个 Agentic App：

- `robot_photographer_agent`
- `lab_workstation_inspection_agent`

App 目录：

```bash
/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps
```

这不是 mock 测试，也不是只看规划 JSON。必须基于真实 Runtime、真实调度器、真实 ROS2 bridge、真实相机/机械臂/导航链路做验证。若现场环境或底层服务不可用，必须明确报告 `BLOCKED`，不要退回 mock，不要伪造成功。

## 总原则

1. 不使用 mock。
2. 不使用 dry-run 作为通过依据。
3. 不把 planner 单元测试当作调度器测试结论。
4. 每条自然语言命令都要从第一性原理解释完整链路：用户输入如何变成调度决策、App 任务、Runtime skill、安全检查、ROS bridge 调用、真实硬件动作或真实相机证据。
5. 所有真实动作必须经过 Runtime 权限、安全检查、资源锁、审计日志。
6. 如果真实机器人环境不满足条件，停止并报告原因，不要绕过 Runtime 直接发底层 ROS topic。

## 架构边界

必须遵守：

- 不修改 `/opt/ros/*`、ROS2/Nav2/MoveIt upstream 或机器人厂商驱动源码。
- Agent App 不允许 import `rclpy`。
- Agent App 不允许直接 publish `/cmd_vel`。
- Agent App 不允许直接订阅 `/scan`、`/odom`、`/tf`。
- Agent App 不允许直接调用 Nav2 或 MoveIt action。
- Runtime 本身不允许 import `rclpy`。
- `rclpy` 只能出现在 ROS2 bridge 包中。
- LLM/Agent 逻辑不能做实时闭环控制。
- 真实底盘、机械臂、相机动作必须通过 Agentic Runtime -> safety/resource/audit -> ROS2 bridge -> ROS2 -> hardware。

## 测试前置条件

在执行任何真实动作前，Codex 必须先检查并记录：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
source /opt/ros/humble/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash
source /home/ubuntu/Agentic_OS_ROS_publish/install/setup.bash 2>/dev/null || true
```

### 1. App 可发现

```bash
PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps \
python3 - <<'PY'
from agentic_runtime.dispatcher.app_index import AppIndex

idx = AppIndex.load("/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps")
for entry in idx.entries:
    print({
        "app_id": entry.app_id,
        "dispatch_enabled": entry.dispatch_enabled,
        "intents": entry.intents,
        "keywords_zh": entry.keywords_zh,
        "risk_classes": entry.risk_classes,
    })
PY
```

必须看到：

- `robot_photographer_agent`
- `lab_workstation_inspection_agent`

### 2. 禁止违规 ROS2 调用

```bash
python3 -m py_compile $(find agentic_apps/robot_photographer_agent agentic_apps/lab_workstation_inspection_agent -name '*.py' -not -path '*/__pycache__/*')

rg -n "import rclpy|from rclpy|/cmd_vel|/scan|/odom|/tf|NavigateToPose|MoveGroup" \
  agentic_apps/robot_photographer_agent \
  agentic_apps/lab_workstation_inspection_agent || true
```

如果命中代码中的违规调用，本测试失败。若只是 README 或测试任务书文本，需要在报告里说明。

### 3. 真实 ROS2/硬件链路 readiness

必须检查：

```bash
ros2 service list | sort | rg "/agentic/safety/check|/agentic/perception/capture_photo|/agentic/robot/get_state|/agentic/world/resolve_place|/agentic/robot/stop" || true
ros2 action list | sort | rg "/agentic/arm/move_camera_pose|/agentic/arm/move_named|navigate" || true
ros2 topic list -t | sort | rg "servo_controller|ros_robot_controller|depth_cam|camera|image_raw" || true
```

拍照真实链路至少需要：

- `/agentic/safety/check`
- `/agentic/perception/capture_photo`
- `/agentic/arm/move_camera_pose`
- `/agentic/arm/move_named`
- `/servo_controller`
- `/ros_robot_controller/bus_servo/set_position`
- `/depth_cam/rgb0/image_raw` 或 profile 中配置的真实 RGB topic 有新帧

巡检真实链路至少需要：

- `/agentic/robot/get_state`
- `/agentic/world/resolve_place`
- `/agentic/robot/stop`
- 导航 action 或 Agentic navigation bridge 可用
- 工位点位能通过 world/place 解析

如果某项缺失，不要 mock，报告为真实环境未就绪。

## 第一性原理追踪要求

这里的“第一性原理”不是只解释外部调用链。必须把新调度器内部的核心状态也解释清楚，尤其是：

- 用户输入进入调度器后，如何变成 `TaskGraph` / `TaskNode` / DAG edge。
- DAG 在每一步如何变化：新增了哪些节点、哪些边、哪些状态从 `waiting` / `ready` / `running` / `completed` / `failed` / `blocked` 发生变化。
- ACB（`AgentControlBlock`）到底在哪里被查、在哪里被改、在哪里参与准入、资源和 syscall 归属。
- ACB 和 DAG 节点之间如何通过 `agent_id`、`app_id`、`session_id`、`syscall_id` 关联。
- 调度器后面如何把 DAG 节点变成 `KernelQuery` / `KernelSyscall`，再进入 Runtime capability / skill 执行链路。

对每条测试命令，Codex 必须输出一张追踪表。表中至少包含：

| 层级 | 必须记录的内容 |
| --- | --- |
| 用户输入 | 原始自然语言文本 |
| 调度器输入 | 传给新调度器的参数、flags、环境变量 |
| App 候选 | AppIndex 发现了哪些 app，每个 app 的 intent/keyword/risk |
| 路由依据 | 调度器为什么选择某个 app，命中了哪个 rule/LLM 输出/score |
| 选中 App | `selected_app_id`、`intent`、`risk_class` |
| App task input | 调度器传给 App 的完整 task input |
| DAG 创建 | 自然语言输入如何生成 `TaskGraph`、`TaskNode`、node capability、query_type、params、edge |
| DAG admission | admission 是否通过，是否检查 forbidden middleware、capability contract、permission/safety/resource schema |
| DAG 调度状态 | submit/tick/dispatch/result ingestion 前后，graph revision、ready queue、node status、running/blocked/completed 集合如何变化 |
| ACB 使用 | 对应 `AgentControlBlock` 的创建/启动/准入/资源/syscall 字段变化 |
| App 计划 | App 生成的 plan，包含 steps、target、requires_motion、needs_confirmation |
| 权限检查 | Runtime 检查了哪些 permission，结果是什么 |
| 资源锁 | 请求了哪些 resource lock，例如 `robot_base`、`arm`、`camera` |
| 安全检查 | `/agentic/safety/check` 的请求 payload 和响应 |
| Runtime skill | 调用了哪些高层 skill/API，例如 `ctx.robot.navigate_to`、`ctx.arm.move_camera_pose`、`ctx.perception.capture_photo` |
| Bridge 调用 | Runtime 到 ROS2 bridge 的 service/action 名称、goal/request |
| 真实硬件/感知结果 | 舵机脉冲、导航结果、照片路径、相机 topic、frame_id、时间戳 |
| 审计 | audit id、JSONL 记录位置、关键字段 |
| 最终输出 | 调度器返回的结构化结果和错误码 |

要求给出文件/函数引用，例如：

- `agentic_os/kernel/agent/models.py`
- `agentic_os/kernel/scheduler/task_graph.py`
- `agentic_os/kernel/scheduler/task_node.py`
- `agentic_os/kernel/scheduler/graph_store.py`
- `agentic_os/kernel/scheduler/admission.py`
- `agentic_os/kernel/scheduler/ready_queue.py`
- `agentic_os/kernel/scheduler/resource_arbiter.py`
- `agentic_os/kernel/scheduler/dispatch.py`
- `agentic_os/kernel/scheduler/lifecycle_integration.py`
- `agentic_os/kernel/scheduler/debug.py`
- `agentic_runtime/dispatcher/...`
- `agentic_apps/robot_photographer_agent/planner.py`
- `agentic_apps/robot_photographer_agent/main.py`
- `agentic_apps/lab_workstation_inspection_agent/app_skills/inspect.py`
- `agentic_runtime/skill_executor/...`
- `agentic_runtime/ros_bridge_client/...`
- `ros2_bridge_src/...`

如果新调度器代码位置不同，先定位新调度器入口和核心类，再补充引用。

## DAG 追踪要求

每条自然语言输入都必须记录调度器内部 DAG 的完整生命周期。不要只写“生成了一个 DAG”，要写清楚每个阶段的状态差异。

必须记录以下阶段：

| 阶段 | 必须记录 |
| --- | --- |
| 0. 输入前 | 当前 scheduler policy、global DAG revision、已有 graph 数、ready queue、running/blocked/completed/failed 节点集合 |
| 1. NL 入口 | 原始自然语言如何进入新调度器入口，入口函数/CLI/HTTP/API 是什么 |
| 2. App/intent 路由 | AppIndex 候选、LLM/rule/score、最终 selected app，不允许只写结论 |
| 3. TaskGraph 构造 | `task_graph_id`、`user_goal_id`、`root_goal`、`agent_id`、`app_id`、`session_id` |
| 4. TaskNode 构造 | 每个 `node_id`、`capability`、`query_type`、`operation_type`、`params`、`required_permissions`、`resources`、`safety_class` |
| 5. DAG edge | 每条 edge 的 `source_id`、`target_id`、edge type、含义，组合任务必须解释依赖顺序 |
| 6. admission | admission/controller 检查了什么，是否拒绝 forbidden ROS/Nav2/MoveIt/原始 topic/action |
| 7. graph_store 写入 | 写入前后 `graph_store.revision`、graph status、node status、全局 DAG counts |
| 8. ready queue | 哪些节点进入 ready queue，priority/critical path/lane 是什么 |
| 9. ACB admit | 每个 ready node 调度前如何通过 ACB 生命周期准入，失败时 upstream ACB error 是什么 |
| 10. resource lease | 调度器为 node 申请了哪些 resource lease，lease_id、TTL、exclusive/shared、holder_agent_id、holder_node_id |
| 11. dispatch | node 如何通过 `CapabilityDispatchAdapter` 变成 `RobotCapabilityQuery` / `SkillQuery` / `LLMQuery` 等 typed query |
| 12. syscall | `KernelService.execute_request(...)` 返回的 `KernelSyscall` id、queue、target、agent_id 是否和 node/ACB 一致 |
| 13. result ingestion | capability 返回后 node status 如何变化，是否产生 environment fact、dynamic graph event、audit event |
| 14. 结束状态 | 最终 DAG revision、每个 node 终态、graph 终态、ready/running/blocked/failed/completed 集合 |

建议优先使用现有调度器调试能力，而不是手工猜测：

- `agentic_os/kernel/scheduler/debug.py` 中的 `SchedulerDebugExporter.snapshot(...)`
- `SchedulerDebugExporter.export_dot(...)`
- scheduler audit event，例如 `scheduler.node.dispatched`、`scheduler.node.completed`、`scheduler.node.failed`、`scheduler.node.blocked`
- Runtime / kernel audit JSONL 中和 `task_graph_id`、`node_id`、`syscall_id` 匹配的记录

如果新调度器没有现成 CLI 导出 DAG 快照，允许添加临时诊断脚本或使用 Python 只读导出，但不能改变调度行为、不能绕过 Runtime、不能直接调用底层 ROS。诊断脚本必须只读取 scheduler/Runtime 状态并输出 JSON。

报告中每条命令都必须给出一个“DAG 变化摘要”，格式至少包含：

```text
before:
  revision: ...
  graphs: ...
  ready_queue: [...]
after_submit:
  revision: ...
  graph_id: ...
  nodes:
    - node_id: ...
      capability: ...
      status: ...
      lane: ...
      resources: [...]
  edges:
    - source: ...
      target: ...
      type: ...
after_dispatch:
  node_id: ...
  status_before: ready
  status_after: running/completed/failed/blocked
  syscall_id: ...
  queue_name: ...
  resource_lease_ids: [...]
final:
  graph_status: ...
  completed_nodes: [...]
  failed_nodes: [...]
  blocked_nodes: [...]
```

## ACB 使用追踪要求

ACB 指 `AgentControlBlock`。它不是 ROS2 节点，也不是 Agent App，而是 AgenticOS kernel 里描述 agent 生命周期、syscall 归属和资源句柄的控制块。测试报告必须解释它在调度器里到底怎样被用到。

必须定位并引用：

- `agentic_os/kernel/agent/models.py` 中的 `AgentControlBlock`
- 创建/启动 agent 的代码路径，例如 `KernelService.create_agent(...)`、`KernelService.start_agent(...)`
- 调度器准入 ACB 的代码路径，例如 `AgentLifecycleManager.admit_syscall(...)` 被哪里调用
- scheduler 生命周期 hook，例如 `agentic_os/kernel/scheduler/lifecycle_integration.py`
- scheduler 资源 lease 和 ACB resource handle 关联路径，例如 `resource_arbiter.py`、agent resource registry 相关代码

每个测试用例必须记录 ACB 的状态变化：

| 阶段 | 必须记录的 ACB 字段 |
| --- | --- |
| 创建后 | `agent_id`、`app_id`、`session_id`、`agent_name`、`status`、`priority` |
| 启动后 | `status` 是否进入 `ready` 或 `running`，`started_at` 是否存在 |
| node admitted 前 | node 的 `agent_id` 是否能找到 ACB，ACB 是否 `accepts_new_syscall()` |
| dispatch 后 | `owned_syscall_ids`、`running_syscall_ids`、`held_syscall_ids` 是否出现本次 `syscall_id` |
| 资源申请后 | `resource_handle_ids` 或 scheduler lease 是否绑定到同一 `agent_id` |
| 完成/失败后 | syscall 是否从 running/held 中移除，资源是否释放，ACB 是否保留正确终态 |

必须解释 ACB 如何影响 DAG：

- 如果 ACB 不存在，节点应被 `blocked` 或 `failed`，错误码应类似 `SCHEDULER_AGENT_NOT_RUNNABLE`，metadata 中应有 upstream ACB/lifecycle 错误。
- 如果 ACB 被 suspend，ready/running 节点如何变成 `suspended` / `blocked`，ready queue 如何变化。
- 如果 ACB 被 kill/terminal，相关 node/graph 如何变成 `cancelled` / `failed`，资源 lease 如何释放。
- 正常执行时，ACB 不替代 DAG；DAG 负责任务依赖和节点状态，ACB 负责 agent 生命周期、syscall 归属和资源占用。

报告中每条命令都必须给出一个“ACB 变化摘要”，格式至少包含：

```text
acb_before:
  agent_id: ...
  app_id: ...
  status: ...
  owned_syscall_ids: [...]
  running_syscall_ids: [...]
  held_syscall_ids: [...]
  resource_handle_ids: [...]
acb_after_admit:
  accepts_new_syscall: true/false
  admission_error: ...
acb_after_dispatch:
  syscall_id: ...
  owned_syscall_ids: [...]
  running_syscall_ids: [...]
  resource_handle_ids: [...]
acb_final:
  status: ...
  owned_syscall_ids: [...]
  running_syscall_ids: [...]
  held_syscall_ids: [...]
  resource_handle_ids: [...]
```

如果现有代码没有把某些 ACB 字段写入审计，报告中要明确写“源码中未暴露该字段”，并说明从哪个对象/快照/只读诊断脚本读取，不能猜。

## 测试用例 A：真实拍照 Agent 调度

### A1. 参数化角度拍照

自然语言输入：

```text
右转2度，下压2度拍照
```

期望：

- 调度器选择 `robot_photographer_agent`。
- intent 为 `parametric_camera_capture`。
- 必须记录调度器 DAG 中这一条输入对应的 node 形态：
  - 如果 DAG 是 App 级节点，记录该 node 如何调用 `robot_photographer_agent`，并说明 App 内部 plan 不等同于 scheduler DAG。
  - 如果 DAG 是 capability 级节点，记录 `arm.move_camera_pose`、`perception.capture_photo`、`arm.move_named/home` 等节点和依赖边。
  - 无论哪一种，都必须给出 `task_graph_id`、`node_id`、`capability`、`query_type`、edge、status 变化。
- 必须记录对应 ACB：
  - `agent_id` 如何生成或查到。
  - node 的 `agent_id` 是否等于 ACB 的 `agent_id`。
  - dispatch 后本次 `syscall_id` 如何进入 ACB 的 syscall/resource 归属链。
- App plan 第一项为 `arm_camera_pose`。
- 角度解析：
  - `yaw_deg = -2`
  - `pitch_deg = -2`
- Runtime 调用 `arm.move_camera_pose`。
- Safety 放行。
- ROS action `/agentic/arm/move_camera_pose` 成功。
- 舵机映射应接近：
  - yaw servo 1 pulse 约 `489`
  - pitch servo 4 pulse 约 `358`
- 随后真实调用 `/agentic/perception/capture_photo`。
- 产出真实图片文件，metadata 中应包含：
  - `topic`
  - `frame_id`
  - `width`
  - `height`
  - `raw_evidence_image_path`
  - `app_image_path`
- 最后执行 `arm_home` 或安全回位动作。

如果使用现有 CLI 做参考，命令形态：

```bash
PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps \
python3 -m agentic_runtime.photo_cli --real --json --allow-arm-motion --yes "右转2度，下压2度拍照"
```

如果新调度器有自己的入口，必须用新调度器入口执行同一条自然语言输入，并把现有 CLI 结果仅作为对照。

### A2. 越界角度拒绝

自然语言输入：

```text
左转91度拍照
```

期望：

- 仍应路由到 `robot_photographer_agent`。
- App 或 Runtime/Safety 必须拒绝。
- DAG 中对应节点不得是 `completed`，必须是 `failed`、`rejected` 或 `blocked` 中语义正确的一种。
- 必须记录拒绝前后 DAG revision、node status、error_code、audit event。
- 必须记录 ACB 是否产生 syscall/resource 归属：
  - 如果 App validation 之前拒绝，应没有真实舵机 syscall 和 resource lease。
  - 如果 Runtime/Safety 拒绝，应记录 syscall id、拒绝层级和资源释放结果。
- 错误码应类似：
  - `CAMERA_YAW_RANGE_INVALID`
- 不得下发真实舵机动作。
- 报告中要说明拒绝发生在哪一层：App validation、Runtime safety，还是 ROS action goal rejection。

## 测试用例 B：真实工位巡检 Agent 调度

### B1. 单工位真实巡检

自然语言输入：

```text
检查工位3
```

期望：

- 调度器选择 `lab_workstation_inspection_agent`。
- intent 为 `lab_workstation_inspection`。
- 必须记录调度器 DAG 中这一条输入对应的 node 形态：
  - 如果 DAG 是 App 级节点，记录 `lab_workstation_inspection_agent` node 和 App 内部高层 API 调用链。
  - 如果 DAG 是 capability 级节点，记录 `world.resolve_place`、`robot.navigate_to`、`robot.inspect_area`、拍照能力之间的节点和边。
  - 不允许把 App 内部 route plan 混写成 scheduler DAG，除非源码中它确实被 materialize 成 `TaskNode`。
- 必须记录 ACB 对该巡检 agent 的准入、syscall 归属和资源 lease。
- App 解析目标为 `工位3`。
- 如果使用 LLM 决定巡检顺序，必须记录输入给 LLM 的 prompt/payload 和 LLM 输出。
- LLM 只能决定语义顺序，不能产生 `/cmd_vel`、Nav2 action goal、舵机 pulse。
- Runtime 最终通过高层 API：
  - `ctx.world.resolve_place("工位3")`
  - `ctx.robot.navigate_to("工位3")`
  - `ctx.robot.inspect_area("工位3")`
  - 需要拍照时通过 `ctx.perception.capture_photo` 或拍照 agent/能力
- 真实导航成功或返回结构化导航失败。
- 若导航环境不可用，应报告真实阻塞原因，不可 mock。

可参考真实脚本：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish/agentic_apps/lab_workstation_inspection_agent
AGENTIC_REAL_ROBOT_APPROVED=1 RETURN_TO="门口" scripts/run_real_lab_inspection.sh "工位3"
```

但新调度器测试必须优先用新调度器入口执行自然语言：

```text
检查工位3
```

脚本只能作为对照或底层 App 验证。

### B2. 多工位真实巡检顺序

自然语言输入：

```text
巡检1，2，3，4，5号工位
```

期望：

- 调度器选择 `lab_workstation_inspection_agent`。
- App 将目标识别为工位 1、2、3、4、5。
- LLM 或 route planner 决定语义访问顺序。
- 必须记录多工位 DAG/plan 的边界：
  - scheduler DAG 是否只有一个巡检 App node。
  - 还是每个工位是一个 `TaskNode`。
  - 如果每个工位是节点，必须列出 `工位1..5` 对应 node、edge、status 变化。
  - 如果不是每个工位一个节点，必须列出 App 内部 route plan，并明确它不属于 scheduler DAG。
- 必须记录：
  - 输入给 LLM/route planner 的目标列表
  - LLM 输出顺序
  - fallback 是否发生
  - 最终 route plan
  - 每一段导航调用的 Runtime API 和结果
- 不允许用字符串硬编码“1、2、3、4、5”直接当物理执行顺序，除非调度器/LLM/route planner 明确输出该顺序并被 App 验证通过。

## 测试用例 C：两个 Agent 的真实组合调度

如果新调度器支持组合任务，测试：

```text
先检查工位3，再右转2度下压2度拍一张照片
```

期望：

- 调度器拆成两个真实子任务或 DAG 节点，或者明确返回结构化不支持。
- 如果支持组合任务，必须记录组合输入被拆解成 DAG 的全过程：
  - 原始输入如何分解为两个 semantic goal。
  - 每个 goal 选中了哪个 app。
  - 是否生成一个 `TaskGraph` 里的两个 `TaskNode`，还是两个 `TaskGraph` 被插入 `GlobalGoalDAG`。
  - 节点/图之间是否存在 precedence edge：巡检完成后才能拍照。
  - 资源是否存在冲突：`robot_base`、`arm`、`camera` 的锁顺序和释放顺序。
  - 失败传播规则：巡检失败后拍照节点是否 blocked/cancelled，拍照失败是否影响已完成巡检节点。
- 子任务 1：
  - app: `lab_workstation_inspection_agent`
  - 目标: `工位3`
  - 真实导航/巡检链路
- 子任务 2：
  - app: `robot_photographer_agent`
  - 角度: `yaw=-2, pitch=-2`
  - 真实机械臂姿态 + 真实拍照
- 必须记录两个子任务之间的依赖关系、DAG revision 变化、ACB 状态变化、资源锁顺序、失败传播策略。
- 如果两个 app 使用两个不同 ACB，必须分别输出两个 ACB 摘要。
- 如果调度器复用同一个 ACB 执行两个 app，必须解释这是设计如此还是实现限制，并引用源码。

如果新调度器当前不支持组合拆解，必须返回结构化不支持错误，例如：

```text
UNSUPPORTED_COMPOSITE_TASK
```

不能把组合任务错误地只交给其中一个 app，也不能报告成功。

## 必须记录真实证据

调度器内部证据必须记录：

- 每条输入的 scheduler debug snapshot 或等价只读 JSON。
- 每条输入的 DOT graph 或等价 edge 列表。
- `task_graph_id`、`user_goal_id`、`node_id`、`agent_id`、`app_id`、`session_id`。
- 每个 node 的 `capability`、`query_type`、`operation_type`、`params`、`resources`、`safety_class`。
- 每个 node 的状态变化序列，例如 `waiting -> ready -> running -> completed`。
- ready queue 前后变化。
- graph/global DAG revision 前后变化。
- `CapabilityDispatchAdapter` 生成的 typed query 类型和关键 metadata。
- `KernelSyscall` id、target、queue、agent_id。

ACB 证据必须记录：

- ACB 创建/启动位置。
- ACB 在 admit 前后的状态。
- `owned_syscall_ids`、`running_syscall_ids`、`held_syscall_ids` 的变化。
- `resource_handle_ids` 或 scheduler resource lease 与 ACB 的关联。
- suspend/kill/失败路径若未测试，也要说明本次未触发，不要假装验证过。

拍照任务必须记录：

- app image path
- raw evidence image path
- metadata path
- image topic
- frame id
- image size
- audit ids
- arm camera pose result，包括 yaw/pitch/pulse

巡检任务必须记录：

- 解析出的工位目标
- world/place resolve 结果
- route plan
- 每个导航目标
- 每次导航结果
- 巡检/拍照证据
- audit ids

审计日志需要定位并摘录关键字段。不要长篇复制整份日志，只摘关键 JSON 字段。

## 不允许的测试方式

以下方式不能作为通过依据：

- `--mock`
- `--dry-run`
- 只调用 planner 但不执行 Runtime
- 只跑 pytest 然后宣称真实调度通过
- 直接 publish `/servo_controller`
- 直接 publish `/cmd_vel`
- 直接调用 Nav2 action 绕过 Agentic Runtime
- 相机没有真实图片却伪造 image path
- LLM 不可用时手写一个“看起来合理”的 LLM 输出冒充真实结果

静态检查、planner 检查可以作为辅助诊断，但最终结论必须来自真实调度器执行。

## 建议的执行顺序

1. 读取本任务书和 `AGENTS.md`。
2. 定位新调度器入口、核心调度函数、AppIndex/App registry 使用方式。
3. 定位 DAG 数据结构、debug snapshot/DOT 导出方式、audit event 位置。
4. 定位 ACB 创建、启动、admit、syscall/resource 归属代码路径。
5. 检查两个 app manifest/config。
6. 检查真实 ROS2 bridge、相机、机械臂、导航 readiness。
7. 为每条自然语言输入建立同一套 trace id：`task_graph_id`、`node_id`、`agent_id`、`syscall_id`、audit id。
8. 执行 A1 真实拍照调度，并导出 DAG/ACB 前后快照。
9. 执行 A2 越界拒绝，并导出 DAG/ACB 前后快照。
10. 执行 B1 单工位真实巡检，并导出 DAG/ACB 前后快照。
11. 执行 B2 多工位真实巡检顺序验证，并导出 DAG/ACB 前后快照。
12. 如果调度器支持组合任务，执行 C；否则记录结构化不支持和 DAG/ACB 状态。
13. 写中文测试报告。

## 测试报告要求

请生成报告：

```bash
/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src/docs/new_scheduler_two_agent_real_test_report.md
```

报告必须包含：

- 测试日期和机器环境。
- 新调度器入口位置。
- 新调度器核心调用链，带文件/函数引用。
- 每条自然语言输入的第一性原理追踪表。
- 每条自然语言输入的 DAG 变化摘要。
- 每条自然语言输入的 DAG snapshot 或 DOT/edge 列表证据。
- 每条自然语言输入的 ACB 变化摘要。
- ACB 在源码中的定义、创建、启动、admit、syscall/resource 归属路径。
- `CapabilityDispatchAdapter` 在源码中的位置、输入的 `TaskNode`、输出的 typed `KernelQuery` 和后续 `KernelSyscall`。
- App 级 DAG 与 App 内部 plan 的边界说明，不能混淆。
- 真实 ROS2 service/action/topic readiness。
- 每条任务的 selected app、intent、risk、confirmation。
- 每条任务的 Runtime skill/API 调用链。
- safety check 请求和响应。
- resource lock 和 audit id。
- 真实照片/导航/机械臂结果。
- 失败项的结构化错误码和原因。
- 是否发现 forbidden ROS2 调用。
- 是否需要同步 Runtime/bridge 或补新调度器测试。

## Done 条件

- 不使用 mock/dry-run 作为通过依据。
- 两个 app 都被新调度器发现。
- 新调度器入口、DAG 数据结构、DAG debug 导出方式被定位清楚。
- ACB 的定义、创建、启动、准入、syscall/resource 归属路径被定位清楚。
- 拍照类输入真实路由到 `robot_photographer_agent`。
- 工位巡检类输入真实路由到 `lab_workstation_inspection_agent`。
- 参数化角度真实执行成功，并能看到真实图片证据。
- 越界角度被拒绝，且没有真实舵机动作。
- 工位巡检能解释 LLM/route planner 如何决定顺序，以及每一步真实调用了什么。
- 每条测试命令都包含 DAG 前后变化、node/edge/status/revision/ready queue 证据。
- 每条测试命令都包含 ACB 前后变化、agent_id/syscall/resource 归属证据。
- 报告清楚说明哪些步骤是 scheduler DAG，哪些步骤是 App 内部 plan，哪些步骤是 Runtime/bridge/hardware。
- 组合任务支持情况被真实验证。
- 输出中文测试报告。
