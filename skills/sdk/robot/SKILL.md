# 通用 Robot SDK

以当前能力目录的 input_schema/output_schema 为机器契约。这里说明单位、语义和使用限制。SDK 不识别木块、不决定抓取点、不维护抓取步骤；应用流程由 App 实现。所有领域方法通过统一的 Kernel 校验、调度、许可和资源锁。成功返回类型化结果，用 `result.field` 读取；字段含义与 output_schema 一致。只调用本轮目录已有的能力。

simulated=true 表示所有数值和反馈均为合成值。physical_pulses 在真实后端来自舵机反馈，模拟后端只是模拟状态。FK/IK 是计算，不是独立测得的末端位姿。目标、预测、反馈与任务目标达成是不同事实。

## robot.status

`await sdk.robot.status()`，无参数。ROS 返回 backend、simulated=false、read_only、nodes、discovery_seconds；mock 返回 backend、simulated=true、position_m。只是节点发现/模拟状态，不是设备健康证明。

## robot.model

`await sdk.robot.model()`，无参数，只读配置的硬件模型。返回 base_frame、joint_ids、gripper_id、workspace_m、joint_pulse_limits、gripper_open_pulse、gripper_closed_pulse、simulated，以及 execution_mode="target_duration"、interpolation="controller"、velocity_limits_enforced=false、acceleration_limits_enforced=false。当前硬件为 1–5 号机械臂、10 号夹爪，脉冲接口是平台相关能力，不可当成角度或米。joint_pulse_limits 是各关节的配置命令范围，不是经过碰撞认证的安全范围；工作区范围也不是碰撞模型。

## robot.snapshot

`await sdk.robot.snapshot()`，无参数，获取新鲜 RGB 图像并保存产物。真实返回 artifact_id、image_path、metadata_path、image_available=true、分辨率、坐标系、采集时间及 simulated=false。mock 只返回合成帧信息，image_available=false，无照片。路径是机器人上的路径，模型不会因此看到图片。

拍照可使用这个接口。示例：
```python
async def main(sdk, apps):
    image = await sdk.robot.snapshot()
    return image
```

## robot.point_cloud

`await sdk.robot.point_cloud(frame="sensor")`；frame 仅为 sensor 或 base。获取新鲜 XYZRGB 点云产物，不做颜色、物体或目标判断。base 模式使用实测关节 FK 与配置的手眼矩阵；缺少标定或帧不匹配会失败，不能退回传感器坐标冒充基座坐标。

返回 artifact_id、points_path、metadata_path、format="xyzrgb_f32_u8_le"、point_count、frame_id、acquired_at、physical_pulses、simulated。二进制每点 15 字节：小端 float32 XYZ（米）+ uint8 RGB。受信任 App 可读取产物；受限生成脚本不能打开文件。不能凭产物路径声称已检测到某个物体。模拟返回包含多个颜色表面的合成场景，不是识别结果。

## robot.transform_points

`await sdk.robot.transform_points(points_m, source_frame, target_frame)`。1–256 个三维米制坐标，通过已有 TF 变换到目标坐标系，返回 points_m、frame_id、simulated。变换不存在就失败，不猜矩阵或帧名；同帧可直接返回。mock 仅配置 mock_base/mock_camera 的合成恒等变换。当前手眼基座变换由 point_cloud(frame="base") 单独处理，不保证所有此类帧都出现在 TF 树中。

## robot.get_joint_state

`await sdk.robot.get_joint_state()`，无参数。读取新鲜舵机反馈，返回 physical_pulses（字符串 ID 到整数脉冲）、acquired_at、unit="pulse"、simulated。不是驱动器命令缓存；不提供力、转矩或接触判断。

## robot.set_joint_pulses

`await sdk.robot.set_joint_pulses(pulses, duration_s=3.0, expected_pulses=None)`。指定一个或多个舵机的绝对整数脉冲目标，如 {"5":600}；目标必须由本轮用户要求或确定性计算明确给出。duration_s 为 0.2–10 秒。expected_pulses 可提供之前的实测参考，状态变化超过容差则拒绝。

真实运动。后端持有资源锁，读取反馈、检查 ID、各关节配置脉冲范围和起点/目标 FK 工作区，再下发一次并检查反馈。目标不受固定的单次脉冲差值限制；夹爪仍受开合标定范围限制。duration_s 原样传给控制器，由控制器进行插补，不由 Agentic 拆成多次命令。时长不是峰值速度或加速度约束，当前不支持 speed/acceleration 参数。返回 command_completed、target_reached、physical_pulses、step、simulated。不自动分段、裁剪目标、改用其他接口或重试。

## robot.offset_joint_pulses

`await sdk.robot.offset_joint_pulses(joint_id, delta_pulse, duration_s=3.0)`。joint_id 为整数，delta_pulse 是非零整数，接口范围 -1000–1000；实际目标必须落在该关节配置范围内，不能把接口范围理解为任意增量都可执行。真实运动；在同一个资源锁与 ROS 工作进程内完成读取当前反馈、计算增量、校验和下发。不要自行用历史脉冲算目标。返回与 set_joint_pulses 相同。

当用户明确要求“5 号舵机脉冲增加 100”时可使用该接口；仍可能因工作区或设备限制被拒绝。

## robot.gripper_state

`await sdk.robot.gripper_state()`，无参数。返回 opening（归一化开口 0–1）、pulse、acquired_at、simulated。1 为配置的完全张开，0 为配置的闭合；不是开口毫米值，也不能证明有无物体。

## robot.set_gripper

`await sdk.robot.set_gripper(opening, duration_s=0.8, expected_pulses=None)`。opening 为 0–1，duration_s 为 0.2–10 秒，真实动作。保持机械臂关节不动，使用设备的开合脉冲标定。返回 opening、pulse、acquired_at、physical_pulses、command_completed、target_reached、simulated。

command_completed 表示指令发送并等待反馈；夹爪可能被物体阻挡，target_reached=false 会作为事实返回，不自动判断抓住物体。应用必须根据自己的目标检查结果；不应因命令完成就报告抓取成功。

## robot.arm_pose

`await sdk.robot.arm_pose()`，无参数。用新鲜关节反馈做 FK，返回 position_m、orientation_xyzw（四元数 XYZW）、frame_id、physical_pulses、simulated。只读，不是外部视觉/跟踪仪的绝对位置测量。

## robot.forward_kinematics

`await sdk.robot.forward_kinematics(pulses)`。提供完整 1–5 号关节整数脉冲，计算 position_m、orientation_xyzw、frame_id、simulated，不发送运动命令。可附带当前完整反馈中的 10 号夹爪值，但不参与机械臂 FK。

## robot.inverse_kinematics

`await sdk.robot.inverse_kinematics(position_m, pitch_deg)`。基座坐标目标，米；俯仰角单位度，-90–90。当前设备仅支持位置加俯仰约束，不是任意六自由度位姿 IK。只计算并用 FK 检查结果，返回 pulses、initial_pulses、target_position_m、predicted_position_m、frame_id、pitch_deg、pitch_error_deg、collision_checked=false、simulated。

位置预测误差最多 3 毫米，俯仰误差最多 3 度，保持当前腕关节脉冲。IK 解不是运动许可，不保证轨迹或碰撞安全；不得绕过关节控制接口直接发布脉冲。

## robot.plan_arm_move

`await sdk.robot.plan_arm_move(position_m, pitch_deg, duration_s=3.0)`。计算一个基座系绝对目标的短时单次运动计划，不移动。duration_s 为 1–10 秒。检查 IK/FK、起点/终点工作区、目标关节范围与物理状态。

返回 id、kind="absolute"、起点/目标/预测、delta_m、frame_id、initial_pulses、pulses、duration_s、有效期、gripper_preserved、collision_checked、simulated；仅真实后端要求完整预测字段。绝对/相对计划均返回 execution_mode="target_duration"、interpolation="controller" 和 checked_constraints：joint_limits/endpoint_workspace/kinematics 为 true，path/collision/velocity/acceleration 为 false。false 表示未检查，不是检查后失败；计划没有完整路径或速度/加速度保证。使用 execute_arm_plan 执行。绝对目标允许改变俯仰，不声称保持原有完整四元数姿态。

## robot.plan_relative_move

`await sdk.robot.plan_relative_move(dx_m=0, dy_m=0, dz_m=0, duration_s=3.0, frame="base")`。只规划基座坐标系相对平移，单位米，向量长度大于 0 且最多 0.05 米；duration_s 为 1–10 秒，frame 当前只支持 base。+Z 为向上，不是相机画面方向。“稍微”等模糊位移必须询问数值。

真实后端保持腕关节、完整姿态误差最多 3 度、位置预测误差最多 3 毫米。返回 kind="relative" 的通用机械臂计划，字段类似 plan_arm_move，另有真实后端的 orientation_error_deg 等。计划只在当前 Kernel 有效，30 秒失效、只能执行一次，不自动重建或跨重启恢复。

## robot.execute_arm_plan

`await sdk.robot.execute_arm_plan(plan_id)`，执行上述绝对或相对计划，真实运动。执行前再检查时效、参考关节、控制器和发布者冲突。返回 plan_id、command_completed、target_reached、physical_pulses、target_position_m、delta_m、frame_id、gripper_preserved、collision_checked=false、simulated。采用关节插补，不保证末端沿直线；无碰撞规划。失败停止，不自动回退或重新规划。

用户明确要求“拍照、抬高 2 厘米、再拍照”时可以组合：
```python
async def main(sdk, apps):
    first = await sdk.robot.snapshot()
    plan = await sdk.robot.plan_relative_move(dz_m=0.02)
    movement = await sdk.robot.execute_arm_plan(plan.id)
    second = await sdk.robot.snapshot()
    return {"first": first, "movement": movement, "second": second}
```

## robot.move

`await sdk.robot.move(distance_m)`，底盘相对位移，米，范围 -10–10。当前只在模拟后端实现；返回 simulated=true、position_m。ROS 后端未提供此能力，不能当作真实导航或行驶接口。

## Metric planning with observed instances

On the LADDER WidowX binding, use the live catalog to discover `perception.locate`, `grasp.plan`, `motion.plan`, `placement.plan`, `push.plan` and `geometry.spatial_relation`. An RGB-D snapshot owns its image, aligned depth and calibration. Supply its artifact ID as `before`. To measure an instance, identify its name, an interior pixel and enclosing pixel bounds in that image. Inspect `status` before using a result. A GrabCut component establishes a measured surface inside the proposed region. Semantic identity and occluded surfaces can need a further observation.

Use the returned `instance_id` with its source frame. `grasp.plan` measures five sections along the principal axis. Its optional zero-based `section` chooses a different observed cross-section. Check jaw span, reach, axis ambiguity and likely obstructions before choosing a candidate. Positions are base-frame metres. Optional `yaw_rad` is relative to the initial downward orientation. A move receipt contains measured TCP, translation and rotation errors, steps and the termination reason. Branch on `target_reached` before actuating at that pose.

For a displacement-based retention check, the verifier needs a pre-grip binding, a closure receipt, a measured same-axis inspection lift and a fresh post-lift view. An identical photograph cannot distinguish two retention hypotheses. On UNKNOWN examine the missing evidence to choose a different view, measurement or verification method. On FAIL reconsider the target and the grasp candidate. A close command and a nonzero opening establish no object identity.

The LADDER aperture binding requires a measured change in tool height exceeding its arrival resolution for visual retention evidence. Before that change, a single close-up can show contact with an object still resting on the table. This binding returns `inspection_motion_missing` and leaves transfer blocked. The policy can inspect the object, acquire the missing evidence, or choose another strategy.

Use `object_id` across camera observations. `perception.locate(before=current_frame, object_id=previous_object_id)` associates observed appearance, depth, shape, and optical flow and returns the new frame-specific instance. An ambiguous association returns UNKNOWN. Relation verification accepts the earlier instance or object IDs and measures both in the supplied current observation. Create a new identity with a named, bounded region only if the current object cannot be associated.

`grasp.plan(top_k=3)` uses the configured planning backend. The geometry backend returns contact sections with yaw and pitch. The GraspGen-X backend returns the full base-frame flange quaternion `orientation_xyzw`. Pass the candidate's quaternion to `move_tip` at its approach, contact and inspection positions. The candidate's control fields describe normalized opening, settling steps and interpolation speed when available. Check the measured motion and closure receipts. A confirmed empty grasp or measured terminal approach miss can use a fresh observation and a different candidate within the same Policy. An uncertain command needs reconciliation first. Cross-frame `object_id` identifies the object. `object_frame` takes an image artifact ID and `instance_id` selects a measurement in that image. Motion plans provide waypoint_poses; use current retention evidence for subsequent lateral transfers.

For a confirmed empty grasp, local recovery can reacquire the object under its existing ID in a fresh observation. If the semantic segmenter cannot resolve the tracked region, a registered RGB-D segmentation backend can try the same identity and image. Require a successful association before another approach. The destination can be measured before transfer once retention is established. A GraspGen-X candidate's `jaw_support` gives the calibrated fully closed gap in metres and observed support counts on each side. Later transfers need their own reachable poses. The approach quaternion is qualified for pickup and inspection.

The current scene frame is `before` for motion and placement. For a held object measured earlier, supply that original artifact ID as `object_frame` and its matching instance ID. Measure the destination in the current frame, including occupancy from earlier placements. Verify each claimed subgoal with current evidence. `evidence.verify(effect="supported_by", artifact_id=..., instance_id=..., destination_id=...)` checks measured footprint and height, then visible identity and release. Retain useful receipts, observations and revision IDs when asking for recovery. Where the scene is occluded, geometric clearance describes the visible surfaces only.

Inspect per-candidate reach results when the snapshot contains measured joints and the device has a calibrated URDF. A numerical `UNRESOLVED` result can warrant another candidate. A `FEASIBLE` result describes a measured-model endpoint. A move to that candidate still needs a live receipt. For a task about tool position, `evidence.verify(effect="tip_at", ...)` can compare the commanded goal with a fresh, owned pose reading. Use the capability description for parameter names and units.

Omit `methods` in effect verification to allow sensor, RGB-D and multi-frame model evidence. Hold the current state while an UNKNOWN is investigated. The tracker uses measured carry and release receipts to predict a search location and checks it against current RGB-D.

For pick and place, grasp.plan accepts a measured destination_id, optional next_instance_id and later_goals in the same frame. The operation_plan contains full pose dictionaries; pass position_m, orientation_xyzw and speed_scale to each move. Execute optional clearance before transit, check payload_held after inspection, release at the release pose, retreat and verify supported_by. Stage costs use the measured controller profile. Physical actions remain individual guarded system calls.
