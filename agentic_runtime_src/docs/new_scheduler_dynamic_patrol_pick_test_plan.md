# New Scheduler Dynamic Patrol + Pick DAG Test Plan

日期：2026-07-07

仓库：`/home/ubuntu/Agentic_OS_ROS_publish`

## 目标

重新设计新调度器真实 DAG 测试，替换此前过窄的四个 case。

本测试必须证明两个场景：

1. 单个 App：用户输入一个 prompt：`我要巡检实验室1-6号工位`
2. 动态新增目标：用户先输入 `我要巡检实验室1-6号工位`，10 秒后又输入 `巡检的时候顺便把1号工位附近的红色方块夹起来`

测试重点不是“动作成功了”这么粗，而是证明：

- 自然语言 prompt 进入 `EnvironmentAwareDAGScheduler.submit_goal(...)`
- planner/compiler 真的把 prompt 变成 `TaskGraph` / `TaskNode` / DAG edges
- 单 App 巡检 DAG 不是一个黑盒 app skill 节点，而是 station-level 可追踪 DAG
- 第二个 prompt 在第一个 DAG 正在执行时进入同一个 live scheduler
- scheduler 对新增 goal 做 global DAG / fusion / dynamic graph update
- ACB、Admission、ReadyQueue、ResourceArbiter、CapabilityDispatchAdapter、KernelService、Runtime safety/audit、ROS2 bridge、真实硬件证据全链路可追踪
- 如果发生资源冲突或任务优先级变化，必须解释抢占、阻塞、等待或重排；不能笼统说“调度了”

## 不接受的通过方式

以下都不能算通过：

- 直接手写 `submit_graph(...)` 当作自然语言 planning 成功
- 只跑 App dry-run
- 只验证 planner JSON
- 只调用 ROS2 topic/action/service 绕过 Runtime
- 只证明单节点 app skill 执行成功
- 第二个 prompt 用新的 Runtime/scheduler 实例执行，而不是注入第一个仍在运行的 scheduler
- 没有 ACB、lease、syscall、audit、bridge/hardware evidence
- 没有说明是否发生抢占/重排，或者把“没发生”说成“发生了”

## 现有能力边界

已发现相关 App：

- `lab_workstation_inspection_agent`
  - manifest：`agentic_apps/lab_workstation_inspection_agent/app.yaml`
  - 权限包含 `robot.move`、`world.read`、`perception.inspect`、`perception.capture`
  - 默认 `allow_autonomous_navigation: true`
  - 默认 `allow_manipulation: false`
- `color_block_grasper_agent`
  - manifest：`agentic_apps/color_block_grasper_agent/app.yaml`
  - 权限包含 `perception.detect.color_block`、`perception.center.color_block`、`manipulation.pick.color_block`、`gripper.control`
  - 默认 `allow_autonomous_navigation: false`
  - 默认 `allow_manipulation: true`

相关系统能力：

- `robot.get_state`
- `world.resolve_place`
- `robot.navigate_to`
- `robot.inspect_area`
- `perception.capture_photo`
- `perception.detect_color_block`
- `perception.center_color_block`
- `manipulation.pick_color_block`
- `gripper.set`
- `arm.move_named`
- `report.say`

## 必须先承认的当前风险

当前仓库里已有的 deterministic DAG compiler 主要覆盖：

- 单工位检查
- 拍照/相机姿态
- 简单 multi-app inspection + photo

它不一定已经支持：

- `1-6号工位` 展开成 6 个 station-level 巡检段
- 第二个 prompt 动态注入正在运行的巡检 DAG
- `color_block_grasper_agent` 作为 secondary ACB 融入已有巡检 DAG
- 对已有 route 做 locality-aware splice / reorder
- 对正在运行的导航做 cancellable preemption

因此本测试计划的结论规则是：

- 如果这些能力缺失，结果必须是 `BLOCKED` 或 `FAIL`
- 不允许临时改成手工 DAG 并宣称自然语言 planning 通过
- 如需添加诊断 runner，可以添加，但 runner 必须调用真实 `EnvironmentAwareDAGScheduler.submit_goal(...)`

## Case 1：单 App 巡检 1-6 号工位

### 用户输入

```text
我要巡检实验室1-6号工位
```

### 期望路由

必须记录 AppIndex 候选：

- `lab_workstation_inspection_agent` 应该命中 `巡检`、`实验室`、`工位`
- `color_block_grasper_agent` 不应成为主 App

最终：

```text
selected_app_id = lab_workstation_inspection_agent
```

### 期望 planning

必须通过：

```text
EnvironmentAwareDAGScheduler.submit_goal(
  goal="我要巡检实验室1-6号工位",
  app_id="lab_workstation_inspection_agent",
  ...
)
```

不允许直接构造 `TaskGraph` 绕过自然语言入口。

planner/compiler 必须把目标解析为：

```text
targets = [工位1, 工位2, 工位3, 工位4, 工位5, 工位6]
route_policy = user_order 或 route_optimizer 明确输出
```

如果 planner 只解析出 `工位1`，该 case 判定 `FAIL`。

如果 planner 只生成一个 `lab_workstation.inspect` 黑盒节点，该 case 判定 `FAIL`，因为看不到 station-level DAG。

### 期望 DAG

最低可接受 DAG：

```text
robot_get_state
  -> resolve_工位1
  -> resolve_工位2
  -> resolve_工位3
  -> resolve_工位4
  -> resolve_工位5
  -> resolve_工位6
  -> navigate_工位1
  -> inspect_工位1
  -> navigate_工位2
  -> inspect_工位2
  -> navigate_工位3
  -> inspect_工位3
  -> navigate_工位4
  -> inspect_工位4
  -> navigate_工位5
  -> inspect_工位5
  -> navigate_工位6
  -> inspect_工位6
  -> report
```

允许 planner 把 `resolve_工位1..6` 设计成并行 ready 节点，但必须解释：

- 为什么可以并行
- ReadyQueue 中多个 resolve 节点的 priority
- 是否发生 reorder

如果路线优化改变顺序，例如不是 1->2->3->4->5->6，必须记录 route plan 和理由。

### 节点要求

每个 `navigate_工位N`：

- capability：`robot.navigate_to`
- params：`{"place": "工位N"}`
- permission：`robot.move`
- resource：`base`
- safety：`require_localized=true`、`require_known_place=true`、`require_estop_released=true`

每个 `inspect_工位N`：

- capability：`robot.inspect_area`
- params：`{"place": "工位N"}`
- permission：`perception.inspect`、`perception.capture`
- resource：`camera`
- safety：`require_known_place=true`

### 必须输出的证据

- before snapshot：
  - scheduler policy
  - global revision
  - existing graph count
  - ready queue
  - running/blocked/completed/failed nodes
- after submit snapshot：
  - `task_graph_id`
  - `user_goal_id`
  - nodes
  - edges
  - graph status
  - graph revision change
- 每个 tick：
  - ready queue before
  - selected node
  - ACB state
  - lease request/result
  - dispatch query type
  - syscall id
  - audit id
  - node final status
- 最终：
  - 6 个 navigate 节点均完成，或明确哪个节点 `BLOCKED/FAILED`
  - 6 个 inspect 节点均完成，或明确哪个节点 `BLOCKED/FAILED`
  - graph status `completed`

### 抢占/重排预期

Case 1 不强制要求发生抢占。

Case 1 可以证明重排，条件是：

- 同一时刻 ready queue 中有多个 resolve 或感知节点
- scheduler 明确记录 priority
- 执行顺序与创建顺序不同

如果整张 DAG 被设计为严格线性，则必须写：

```text
没有抢占；没有实际重排；原因是每个 tick 只有一个 ready node。
```

不能谎称发生了抢占/重排。

## Case 2：10 秒后动态新增红色方块夹取目标

### 用户输入时间线

T0：

```text
我要巡检实验室1-6号工位
```

T0 + 10s：

```text
巡检的时候顺便把1号工位附近的红色方块夹起来
```

### 关键要求

第二个 prompt 必须注入同一个 live scheduler。

不允许：

- 停止第一个 graph 后再跑第二个
- 用新 Runtime 实例跑第二个
- 手工把 pick DAG 拼好再 `submit_graph`
- 直接调用 color block app main 绕过 scheduler

必须调用：

```text
EnvironmentAwareDAGScheduler.submit_goal(
  goal="巡检的时候顺便把1号工位附近的红色方块夹起来",
  app_id=<由路由得出>,
  ...
)
```

### 期望路由

第一个 prompt：

```text
selected_app_id = lab_workstation_inspection_agent
```

第二个 prompt：

```text
selected_app_id = color_block_grasper_agent
```

同时 scheduler/fusion 必须识别第二个 prompt 与第一个巡检 DAG 的关系：

```text
anchor_place = 工位1
anchor_segment = 巡检 DAG 中的 工位1 段
operation = pick red color block near 工位1
```

### 期望 global DAG / fusion

新增 prompt 后，不应产生两个完全独立互不相关的 DAG。

期望出现以下任一种结构：

1. 单个 global envelope graph：

```text
lab_workstation_inspection_agent segment
  + color_block_grasper_agent segment
  + cross-app edges
```

2. 两个 graph，但 global DAG 中有 cross-graph dependency：

```text
巡检 graph 的 navigate/inspect 工位1 节点
  -> pick graph 的 red block detection/pick 节点
  -> 巡检 graph 后续 navigate 工位2 节点
```

必须记录：

- `global_envelope_id` 或 fusion plan id
- primary ACB：`lab_workstation_inspection_agent`
- secondary ACB：`color_block_grasper_agent`
- second goal 的 `agent_id/app_id/session_id`
- cross-app/cross-graph edge
- `scheduler.global_envelope.created` 或 `scheduler.fusion.*` audit event

### 期望 splice 后 DAG

理想 splice：

```text
robot_get_state
  -> resolve_工位1..6
  -> navigate_工位1
  -> inspect_工位1
  -> detect_red_block_near_工位1
  -> center_red_block
  -> capture_pre_pick_evidence
  -> pick_red_block
  -> arm_home_holding_gripper
  -> verify_red_block_held
  -> navigate_工位2
  -> inspect_工位2
  -> ...
  -> navigate_工位6
  -> inspect_工位6
  -> report
```

如果 T0+10s 时 `工位1` 已经完成且机器人已经离开，允许 replan：

```text
current_safe_point
  -> navigate_back_to_工位1
  -> detect/center/pick/verify
  -> resume_remaining_patrol
```

但必须明确：

- 为什么不能直接在原位置夹取
- 插入了哪些 return/resume 节点
- 原巡检 DAG 哪些边被替换或新增

### Pick 子图节点要求

最低可接受 pick 子图：

```text
detect_red_block_near_工位1
  capability = perception.detect_color_block
  params = {color: "red", target: "工位1附近"}
  resources = camera, color_block_detector

center_red_block
  capability = perception.center_color_block
  params = {color: "red", target: "工位1附近"}
  resources = camera, arm, color_block_detector

pick_red_block
  capability = manipulation.pick_color_block
  params = {color: "red", target: "workspace", detection: <detect result>}
  resources = arm, gripper, camera, manipulation_backend

verify_red_block_held
  capability = perception.verify_held_color_block
  resources = camera, held_color_block_verifier
```

如果实际 app 需要 `capture_photo`、`gripper.set`、`arm.move_named` 等额外节点，也必须列出来。

### 抢占预期

抢占不是永远必须发生。必须按 T0+10s 时现场状态判断。

必须输出一张判断表：

| T0+10s 当前运行节点 | 期望行为 |
| --- | --- |
| 正在 `navigate_工位1` | 不抢占；等待到达工位1后 splice pick 子图 |
| 已到 `inspect_工位1` | 不抢占 inspect；pick 子图等待 camera 资源释放 |
| 已 ready 但未 dispatch `navigate_工位2` | 重排：pick 子图优先于 `navigate_工位2` |
| 已 dispatch `navigate_工位2` 且可取消 | 允许请求 preemption/cancel，插入返回/夹取子图，再 resume |
| 正在执行 non-preemptible manipulation | 不抢占；第二 goal blocked/waiting，并说明资源 |

必须记录：

- 是否调用 `PreemptionManager.request_preemption(...)`
- `scheduler.preemption.requested`
- `scheduler.preemption.accepted` 或 `scheduler.preemption.rejected`
- 如果 accepted：
  - 被抢占 node id
  - 被抢占 syscall id
  - cancel/stop 的 Runtime syscall
  - 原 node 变成 `suspended/cancelled/stale` 还是重建 resume node
- 如果 rejected：
  - reason
  - blocked node
  - 等待的 resource

如果测试中没有触发抢占，不能判 PASS 于“抢占测试”；只能写：

```text
Dynamic injection PASS, preemption NOT_TRIGGERED because ...
```

### 重排预期

必须证明至少一种重排行为，除非现场状态使其无法触发并明确 `BLOCKED`。

推荐可控触发点：

1. 第一个 graph 已经完成 `inspect_工位1`
2. `navigate_工位2` 还在 ready queue，尚未 dispatch
3. 10 秒注入第二 prompt
4. scheduler/fusion 将 pick 子图插入到 `navigate_工位2` 之前

必须记录：

```text
before injection ready_queue:
  [navigate_工位2, ...]

after injection/fusion ready_queue:
  [detect_red_block_near_工位1 或 center_red_block, navigate_工位2, ...]
```

如果 ready queue 顺序没有变化，但新增了必须等待的 dependency，也要说明这不是 reorder，而是 dependency gating。

## 必须生成的测试产物

每次执行必须生成一个 run root，例如：

```text
/tmp/agentic_new_scheduler_dynamic_patrol_pick/<timestamp>/
```

目录内至少包含：

- `trace.json`
- `case_1_single_app_patrol.json`
- `case_2_dynamic_pick_injection.json`
- `scheduler_before.json`
- `scheduler_after_submit_1.json`
- `scheduler_before_injection.json`
- `scheduler_after_submit_2.json`
- `scheduler_final.json`
- `dag_before_injection.dot`
- `dag_after_injection.dot`
- `dag_final.dot`
- `dag_before_injection.mmd`
- `dag_after_injection.mmd`
- `dag_final.mmd`
- `audit_tail.jsonl`
- `summary.md`

## 诊断 runner 要求

允许新增诊断脚本，例如：

```text
agentic_runtime_src/scripts/new_scheduler_dynamic_patrol_pick_trace.py
```

但它必须满足：

- 第一 prompt 调用真实 `EnvironmentAwareDAGScheduler.submit_goal(...)`
- 第二 prompt 在同一个 scheduler 实例上调用真实 `submit_goal(...)`
- 不允许直接 `submit_graph(...)` 作为通过依据
- 不允许直接调用 ROS2 topic/action/service 完成能力动作
- 只允许 ROS CLI 做 readiness/证据读取，不允许作为执行路径
- tick loop 必须能在第一个 graph 运行期间注入第二 prompt
- 如果 `tick()` 同步阻塞在长导航 syscall 中，runner 必须使用线程或 Runtime 支持的 async 调度方式注入第二 prompt，并记录线程/时序

## 真实硬件 readiness

Case 1 至少需要：

- `/agentic/robot/get_state`
- `/agentic/world/resolve_place`
- `/agentic/robot/navigate_to_place`
- `/agentic/perception/inspect_area`
- `map -> base_link`
- 工位1-6 均可 resolve
- Nav2 active
- lidar/odom/tf 正常
- camera topic 有真实帧

Case 2 还需要：

- `/agentic/perception/detect_color_block`
- `/agentic/perception/center_color_block`
- `/agentic/manipulation/pick_color_block`
- `/agentic/perception/verify_held_color_block`
- `/agentic/gripper/set`
- `/servo_controller`
- 真实红色方块在 1 号工位附近可见/可夹取

若缺失任何必要项：

```text
case_status = BLOCKED
blocking_reason = 明确缺失项
```

## PASS / FAIL / BLOCKED 标准

### Case 1 PASS

必须同时满足：

- prompt 经 `submit_goal(...)` 进入新 scheduler
- `selected_app_id=lab_workstation_inspection_agent`
- `targets=[工位1..工位6]`
- station-level DAG 存在，不是黑盒单节点
- 6 个 navigate/inspect 段都有 node/edge/syscall/audit
- 每个运动节点有 `base` lease
- Runtime safety/audit/bridge evidence 完整
- graph completed

### Case 1 FAIL

任一情况即 FAIL：

- 只解析出一个工位
- 只生成一个黑盒 app skill 节点
- 绕过 Runtime 或 ROS bridge
- 缺少 DAG edge/ready queue/tick 证据

### Case 2 PASS

必须同时满足：

- 第二 prompt 在第一个 graph 未结束时注入同一个 scheduler
- 第二 prompt 路由到 `color_block_grasper_agent`
- 出现 global DAG/fusion/cross-app dependency
- pick 子图锚定 `工位1附近`
- 新增节点与巡检 DAG 发生 splice/reorder 或明确 dependency gating
- 资源冲突由 ResourceArbiter 管理，不绕过 Runtime
- 如果触发抢占，必须有 preemption audit；如果未触发，必须说明 why not
- pick 成功或因真实硬件/感知缺失明确 BLOCKED，不伪造成功

### Case 2 FAIL

任一情况即 FAIL：

- 第二 prompt 等第一个 graph 完成后才跑
- 使用新 scheduler 实例
- 手工 submit_graph 冒充自然语言 planning
- 两个 graph 完全互不相关，没有 fusion/global DAG/cross-edge
- 没有说明抢占/重排状态

### BLOCKED

以下情况 BLOCKED：

- LLM/provider 必需但不可用
- Runtime/bridge 不可用
- Nav2/localization 不可用
- 工位1-6 任一无法 resolve
- 红色方块真实感知/夹取 bridge 不可用
- 真实硬件不在安全条件下
- 当前 scheduler 不支持动态 injection/fusion，但必须明确缺失模块/函数

## 报告格式

最终报告必须写入：

```text
agentic_runtime_src/docs/new_scheduler_dynamic_patrol_pick_execution_report.md
```

报告必须包含：

- 两条原始用户 prompt
- 每条 prompt 的 route/planning 说明
- AppIndex 候选和选择依据
- DAG 图，至少 Mermaid + DOT
- before/after_submit/before_injection/after_injection/final snapshot
- 每个 node 的 capability/params/permissions/resources/safety
- 每条 edge 的来源/目标/语义
- 每个 tick 的 ready queue、dispatch decision、node status transition
- ACB 创建/启动/状态变化
- Admission 结果
- ResourceArbiter lease
- Preemption/reorder 判断表
- KernelService syscall
- Runtime audit id
- ROS2 bridge action/service
- 真实硬件/感知 evidence
- PASS/FAIL/BLOCKED 结论
- 剩余风险和下一步

## 建议执行命令

实现诊断 runner 后，建议命令：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
source /opt/ros/humble/setup.bash
source /home/ubuntu/agentic_ws/install/ros2_bridge/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash

python3 agentic_runtime_src/scripts/new_scheduler_dynamic_patrol_pick_trace.py \
  --execute-real-motion \
  --prompt-1 '我要巡检实验室1-6号工位' \
  --inject-after-s 10 \
  --prompt-2 '巡检的时候顺便把1号工位附近的红色方块夹起来' \
  --run-root /tmp/agentic_new_scheduler_dynamic_patrol_pick
```

如果 runner 尚不存在，第一步不是跑假测试，而是实现该 runner，并保证它满足上面的诊断 runner 要求。
