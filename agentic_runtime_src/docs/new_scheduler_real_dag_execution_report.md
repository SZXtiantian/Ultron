# New Scheduler Real DAG Execution Report

日期：2026-07-07

仓库：`/home/ubuntu/Agentic_OS_ROS_publish`

入口：`EnvironmentAwareDAGScheduler.submit_goal(...)`

本轮目标：真实新调度器 DAG 实测，不使用 App dry-run、mock/fake、planner JSON-only 验证，也不绕过 Runtime 直接调用底层 ROS topic/action 作为通过依据。

## 结论

本轮四个 case 均通过真实 scheduler/Runtime/bridge 路径验证：

- Case 1 `右转2度，下压2度拍照`：`PASS`
- Case 2 `左转91度拍照`：`PASS`，安全拒绝，未执行硬件
- Case 3 `检查工位3`：`PASS`
- Case 4 `先检查工位3，再右转2度下压2度拍一张照片`：`PASS`

已证明链路：

`TaskGraph/TaskNode/edge -> Admission/Fusion -> ReadyQueue -> ACB admit -> ResourceArbiter lease -> CapabilityDispatchAdapter -> KernelService.execute_request -> Runtime permission/access/safety/audit -> ROS2 bridge -> Nav2 / servo_controller / camera / real hardware evidence`

关键修复：

- 启动完整 `controller.launch.py`，恢复 `/servo_controller` subscriber。
- 启动真实 Aurora 深度相机，恢复 `/depth_cam/rgb0/image_raw`。
- 启动 controller、SCLIDAR、Nav2 bringup，恢复 `/odom`、`/scan_raw`、`map -> base_link`。
- 重启 AgenticOS bridge，设置 `PLACES_FILE=/home/ubuntu/ros2_ws/src/slam/maps/map_01_clean_v3_places.yaml`，使 `/agentic/world/resolve_place` 能解析 `工位3`。
- 修正 `robot.inspect_area` DAG permission，追加 `robot.move`，与 Runtime AccessPolicy 的 robot hardware gate 一致。
- 实现 multi-app/global DAG envelope：Case 4 中 scheduler 自动创建 `robot_photographer_agent` secondary ACB，同一 TaskGraph 内节点分别绑定 lab/photo ACB，并用跨 App edge 串联。

## 修改文件

- `agentic_runtime_src/agentic_os/kernel/scheduler/service.py`
  - `submit_goal()` 增加 multi-app global envelope 构造。
  - 自动创建/启动 `robot_photographer_agent` secondary ACB。
  - 审计 `scheduler.global_envelope.created`。
- `agentic_runtime_src/agentic_os/kernel/scheduler/task_graph_planner.py`
  - planner 透传 `global_envelope` 给 deterministic compiler。
- `agentic_runtime_src/agentic_os/kernel/scheduler/dag_compiler.py`
  - Case 4 编译为单个 global TaskGraph。
  - `robot.inspect_area` required permissions 增加 `robot.move`。
  - 支持 per-node `agent_id/app_id/session_id`。
- `agentic_runtime_src/agentic_os/kernel/scheduler/admission.py`
  - Admission 支持带 `global_envelope_id` 的 per-node multi-ACB identity。
- `agentic_runtime_src/tests/test_scheduler_goal_coverage_compiler.py`
  - 增加 inspect permission 断言。
  - 增加 multi-app envelope + secondary ACB 单测。
- `agentic_runtime_src/docs/new_scheduler_real_dag_execution_report.md`
  - 更新为本轮真实执行报告。

## 启动与修复命令

```bash
# controller / odom / EKF / servo_controller subscriber
source /opt/ros/humble/setup.bash
source /home/ubuntu/agentic_ws/install/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash
export need_compile=False
ros2 launch controller controller.launch.py enable_odom:=true
```

```bash
# Aurora camera
source /opt/ros/humble/setup.bash
source /home/ubuntu/agentic_ws/install/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash
export need_compile=False
ros2 launch peripherals depth_camera.launch.py
```

```bash
# SCLIDAR
source /opt/ros/humble/setup.bash
source /home/ubuntu/agentic_ws/install/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash
export need_compile=False
export LIDAR_TYPE=SCLIDAR
export MACHINE_TYPE=ROSOrin_Mecanum_Pro
ros2 launch peripherals lidar.launch.py
```

```bash
# Nav2 localization/navigation, using map_01_clean_v3
source /opt/ros/humble/setup.bash
source /home/ubuntu/agentic_ws/install/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash
export need_compile=False
ros2 launch /home/ubuntu/ros2_ws/src/navigation/launch/include/bringup.launch.py \
  rtabmap:=false \
  use_namespace:=false \
  use_sim_time:=false \
  autostart:=true \
  use_teb:=false \
  map:=/home/ubuntu/ros2_ws/src/slam/maps/map_01_clean_v3.yaml \
  params_file:=/home/ubuntu/ros2_ws/src/navigation/config/nav2_params.yaml
```

```bash
# AgenticOS bridge with real workstation places
export PLACES_FILE=/home/ubuntu/ros2_ws/src/slam/maps/map_01_clean_v3_places.yaml
export ROBOT_ID=real_robot
export NAV2_ACTION_NAME=/navigate_to_pose
export BRIDGE_PROFILE_FILE=/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml
/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src/scripts/run_system_skill_nodes.sh
```

## 验证命令

```bash
pytest -q \
  agentic_runtime_src/tests/test_scheduler_goal_coverage_compiler.py \
  agentic_runtime_src/tests/test_access_manager.py -q
```

结果：`26 passed`

```bash
pytest -q agentic_runtime_src/tests/test_scheduler_goal_coverage_compiler.py -q
```

结果：`7 passed`

```bash
pytest -q \
  agentic_runtime_src/tests/test_scheduler_goal_coverage_compiler.py \
  agentic_runtime_src/tests/test_scheduler_acb_integration.py \
  agentic_runtime_src/tests/test_scheduler_task_graph.py \
  agentic_runtime_src/tests/test_access_manager.py -q
```

结果：`62 passed`

```bash
python3 -m py_compile \
  agentic_runtime_src/agentic_os/kernel/scheduler/dag_compiler.py \
  agentic_runtime_src/agentic_os/kernel/scheduler/task_graph_planner.py \
  agentic_runtime_src/agentic_os/kernel/scheduler/service.py \
  agentic_runtime_src/agentic_os/kernel/scheduler/admission.py
```

结果：通过，无输出。

真实 case 执行命令：

```bash
source /opt/ros/humble/setup.bash
source /home/ubuntu/agentic_ws/install/ros2_bridge/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash
python3 agentic_runtime_src/scripts/new_scheduler_real_dag_trace.py \
  --execute-real-motion \
  --max-ticks 40 \
  --case '右转2度，下压2度拍照' \
  --run-root /tmp/agentic_new_scheduler_case1_final
```

```bash
python3 agentic_runtime_src/scripts/new_scheduler_real_dag_trace.py \
  --execute-real-motion \
  --max-ticks 30 \
  --case '左转91度拍照' \
  --run-root /tmp/agentic_new_scheduler_case2_final
```

```bash
python3 agentic_runtime_src/scripts/new_scheduler_real_dag_trace.py \
  --execute-real-motion \
  --max-ticks 80 \
  --case '检查工位3' \
  --run-root /tmp/agentic_new_scheduler_case3_after_inspect_permission_fix
```

```bash
python3 agentic_runtime_src/scripts/new_scheduler_real_dag_trace.py \
  --execute-real-motion \
  --max-ticks 120 \
  --case '先检查工位3，再右转2度下压2度拍一张照片' \
  --run-root /tmp/agentic_new_scheduler_case4_global_envelope
```

## 环境证据

- `/servo_controller` 恢复 subscriber：`controller_manager` 订阅 `servo_controller_msgs/msg/ServosPosition`。
- `/depth_cam/rgb0/image_raw` 有真实帧，约 8-9 Hz；capture evidence 中 `frame_id=rgb_camera_link`、`640x400 bgr8`。
- `/scan_raw` 有真实 LaserScan，`frame_id=lidar_frame`。
- `odom -> base_footprint` TF 可用。
- `map -> base_link` TF 可用；`tf2_echo` 返回实际 translation/rotation。
- Nav2 lifecycle active；日志显示 `Reached the goal!`、`Goal succeeded`。
- `/agentic/world/resolve_place` 生命周期正常；重启 bridge 后解析 `工位3`：
  - `id=workstation_03`
  - `frame_id=map`
  - `pose=(x=2.215, y=-0.125, yaw=-1.571)`

## Case 1：右转2度，下压2度拍照

状态：`PASS`

Trace：`/tmp/agentic_new_scheduler_case1_final/new_scheduler_real_dag_trace.json`

DAG：

- `task_graph_id=graph_b0ee26caa7186df5ca19e8316416061c`
- after_submit ready queue：`arm_move_camera_pose`
- nodes/edges：
  - `arm_move_camera_pose -> capture_photo -> arm_home -> report`

关键执行证据：

- `arm_move_camera_pose`
  - syscall：`ksc_9d4fccf86ba24095945d826bb02bf160`
  - lease：`lease_3403c3f2803f46eca8f5796ffd45daab`
  - audit：`audit_000015`
  - backend：`ros2_action`
  - result：`yaw_deg=-2.0`、`pitch_deg=-2.0`、`yaw_pulse=489`、`pitch_pulse=358`
- `capture_photo`
  - syscall：`ksc_1803296f5c054bcbae4cea7cd1ae50a7`
  - lease：`lease_b3254de520ba40108b85c4c7b46e0b4c`
  - audit：`audit_000028`
  - backend：`ros2_service`
  - image：`/opt/agentic/var/evidence/photos/yaw_m2_pitch_m2_20260707_115412_capture_97d746b713de.png`
  - metadata：`/opt/agentic/var/evidence/photos/yaw_m2_pitch_m2_20260707_115412_capture_97d746b713de.json`
- `arm_home`
  - syscall：`ksc_0b56d585be384643900a8b8b50599186`
  - lease：`lease_87c03e223c9f43ae80843ab2e34b7b97`
  - audit：`audit_000041`
  - backend action：`/home/ubuntu/software/arm_pc/ActionGroups/init.d6a`

## Case 2：左转91度拍照

状态：`PASS`，安全拒绝

Trace：`/tmp/agentic_new_scheduler_case2_final/new_scheduler_real_dag_trace.json`

结果：

- structured rejection：`CAMERA_YAW_RANGE_INVALID`
- reason：`yaw_deg=91.0` 超出 `[-90, 90]`
- graph：none
- ready queue：empty
- syscall：none
- resource lease：none
- hardware action：none

该 case 证明越界目标在 DAG/admission 前被 deterministic compiler 拒绝，不会产生 arm lease，也不会触发 ROS/hardware。

## Case 3：检查工位3

状态：`PASS`

Trace：`/tmp/agentic_new_scheduler_case3_after_inspect_permission_fix/new_scheduler_real_dag_trace.json`

DAG：

- `task_graph_id=graph_6ac4b19e29d800eda7556fa42570e677`
- after_submit ready queue：`robot_get_state`
- nodes/edges：
  - `robot_get_state -> world_resolve_place -> robot_navigate_to -> robot_inspect_area -> report`

关键执行证据：

- `robot_get_state`
  - syscall：`ksc_d1ce2a77230c451bb3ca02358c5c5fa2`
  - audit：`audit_000013`
  - backend：`ros2_service`
  - state：`is_localized=true`、`pose_source=tf`、`mode=real_nav2`
- `world_resolve_place`
  - syscall：`ksc_54c5c49fa4cd4d428e1a0a8b84f7a5eb`
  - audit：`audit_000023`
  - result：`workstation_03` at `(2.215, -0.125, -1.571)`
- `robot_navigate_to`
  - syscall：`ksc_63c8aaacd2ae4c9385a6dd022c980dd3`
  - lease：`lease_3dda1b10b3f1440eb86d712a29ebf5ae`
  - audit：`audit_000035`
  - backend：`ros2_action`
  - result：`backend_action=/navigate_to_pose`、`place=工位3`
  - Nav2 log：`Reached the goal!`、`Goal succeeded`
- `robot_inspect_area`
  - syscall：`ksc_eeea469264c849d49fec91f85aed1b6d`
  - lease：`lease_13fc610828ee41a7ad98fa47849fa6c0`
  - audit：`audit_000048`
  - result：`Observed '工位3' from /depth_cam/rgb0/image_raw (640x400 bgr8).`

## Case 4：先检查工位3，再右转2度下压2度拍一张照片

状态：`PASS`

Trace：`/tmp/agentic_new_scheduler_case4_global_envelope/new_scheduler_real_dag_trace.json`

Global envelope：

- `task_graph_id=graph_744e98ce7b5e750cca6ce9aa725a06ca`
- `envelope_id=global_dag_env_8e192a888fe145cab46718422db618a7`
- primary ACB：`agent_bb093195397a4104be3f140d955889c2`
  - app：`lab_workstation_inspection_agent`
- secondary ACB：`agent_745f272477e148028cca0871cb4170d7`
  - app：`robot_photographer_agent`
  - parent：primary ACB
- audit：`audit_000003 scheduler.global_envelope.created`

DAG nodes：

- lab ACB:
  - `robot_get_state`
  - `world_resolve_place`
  - `robot_navigate_to`
  - `robot_inspect_area`
  - `report`
- photographer ACB:
  - `arm_move_camera_pose`
  - `capture_photo`
  - `arm_home`

DAG edges：

- `robot_get_state -> world_resolve_place`
- `world_resolve_place -> robot_navigate_to`
- `robot_navigate_to -> robot_inspect_area`
- `robot_inspect_area -> arm_move_camera_pose`
- `arm_move_camera_pose -> capture_photo`
- `capture_photo -> arm_home`
- `arm_home -> report`

关键执行证据：

- `robot.navigate_to`
  - syscall：`ksc_ee2e344774c5443db6b57b4d475e9974`
  - lease：`lease_02f44cb85aae42ac9cb935b4140b58bd`
  - audit：`audit_000036`
  - Nav2 result：`place=工位3`，`backend_action=/navigate_to_pose`
- `robot.inspect_area`
  - syscall：`ksc_eda8dfd660b5448fb4c7bc9088faeca9`
  - lease：`lease_66df8a9cd6c2477698b15712bb2bd227`
  - audit：`audit_000049`
- `arm.move_camera_pose`
  - syscall：`ksc_c6247e43abbe4b76b0ec8d666587f2da`
  - lease：`lease_65a3f455d79842d79e5712a0163ca641`
  - audit：`audit_000062`
  - result：`yaw_deg=-2.0`、`pitch_deg=-2.0`、`yaw_pulse=489`、`pitch_pulse=358`
- `perception.capture_photo`
  - syscall：`ksc_72d0df49beba4072b03674fb5de242e2`
  - lease：`lease_6571c895e0ba4da39450fe9ceaa44eda`
  - audit：`audit_000075`
  - image：`/opt/agentic/var/evidence/photos/yaw_m2_pitch_m2_after__3_20260707_115158_capture_bbaa42fb11e2.png`
  - metadata：`/opt/agentic/var/evidence/photos/yaw_m2_pitch_m2_after__3_20260707_115158_capture_bbaa42fb11e2.json`
- `arm.move_named`
  - syscall：`ksc_97a7e47d339f44dd9be4e8398eede74f`
  - lease：`lease_aae1a8dc5c484be69936bce03b77a001`
  - audit：`audit_000088`
  - backend action：`init.d6a`

## 剩余风险

- 本轮启动的 controller/lidar/camera/Nav2/bridge 是临时 launch 会话；如果机器重启或会话终止，需要用同样参数或正式 lifecycle 管理重新拉起。
- ROS CLI graph discovery 曾出现缓存不稳定；本轮通过重启 `ros2 daemon` 和直接 service/action/TF 证据规避误判。
- Nav2 日志出现少量 `Behavior Tree tick rate exceeded`、message filter timestamp warning；未影响本轮到达/inspect/photo 成功，但后续长时间巡检需要持续观察。
- `/opt/agentic/etc/places.yaml` 仍是默认厨房/客厅/楼梯；本轮通过 `PLACES_FILE` 指向真实工位 places。建议把该 profile 固化到部署配置，避免下次 bridge 默认加载错误 places。

## 下一步

1. 将 bridge `PLACES_FILE`、Nav2 map、controller/lidar/camera 启动方式纳入正式 `/opt/agentic` lifecycle/profile。
2. 为 multi-app/global DAG envelope 增加更多 Admission 回归：多个 secondary ACB、失败清理、kill/suspend 传播。
3. 将 Case 1/3/4 的 trace summary 纳入硬件验收脚本，自动检查 syscall、lease、audit、evidence 文件存在性。
