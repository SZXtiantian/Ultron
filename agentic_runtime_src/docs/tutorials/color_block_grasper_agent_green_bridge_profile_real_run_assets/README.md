# Green Block Real Run With Bridge Profile

本目录记录 2026-07-01 20:09-20:11 Asia/Shanghai 的绿色颜色块真机抓取实验。

## 结论

- 本轮明确使用 `/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml` 启动 Agentic ROS2 bridge。
- 真实机械臂动作执行完成，`manipulation.pick_color_block` 返回成功。
- 抓后相机图显示绿色块已经离开桌面中央，出现在夹爪区域附近。
- Agentic app 的正式结果仍为失败：`COLOR_BLOCK_PICK_VERIFICATION_FAILED`。
- 失败原因不是 pick action 失败，而是 `perception.verify_held_color_block` 在 Runtime kernel syscall 层超时：`KERNEL_SYSCALL_TIMEOUT`。

## 关键文件

| 文件 | 内容 |
| --- | --- |
| `images/_contact_sheet.png` | 本轮相机证据总览 |
| `images/00_precheck_camera_view.png` | 运行前相机画面 |
| `images/01_center_color_block_debug.png` | 绿色块视觉居中调试图 |
| `images/02_detect_color_block_debug.png` | 绿色块检测调试图 |
| `images/03_pre_pick_evidence.png` | 抓取前证据照片 |
| `images/04_post_pick_evidence.png` | 抓取后证据照片 |
| `runtime/green_bridge_profile_app_result.json` | Runtime app 原始返回 |
| `runtime/syscalls.jsonl` | 本 session 的 kernel syscall 记录 |
| `logs/sess_ceb298e9329a_audit.jsonl` | 本 session 的 audit 记录 |
| `rosorin_arm_camera.bridge_profile.used.yaml` | 本轮使用的 profile 备份 |
| `run_summary.json` | 本轮整理后的摘要 |

## 使用的参数来源

本轮启动 bridge 的 profile 是：

```text
/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml
```

SHA256：

```text
72d99f21440451740e2dab6dbabd3b1d9b00f570b45ea48b0182ffd64278e9af
```

关键抓取参数：

```text
green LAB min/max       = [90, 90, 126] / [230, 120, 150]
center target           = [0.52, 0.78]
center tolerance        = 0.045
center base limits      = [100, 900]
center pitch limits     = [100, 260]
workspace z bounds      = [-0.1, 0.36]
pick_x_offset_m         = 0.005
pick_y_offset_m         = 0.005
pick_z_offset_m         = 0.034
pregrasp_height_m       = 0.04
lift_height_m           = 0.08
gripper_open            = 150
gripper_close           = 650
held verify ROI x       = [0.20, 0.92]
held verify ROI y       = [0.72, 1.00]
held depth delta        = 0.09
```

## Runtime Step Summary

| Step | Skill | Result |
| --- | --- | --- |
| `check_robot` | `robot.get_state` | 成功 |
| `check_arm_gripper` | `arm.get_state` | 成功 |
| `prepare_arm_pose` | `arm.move_named` | 成功 |
| `center_color_block` | `perception.center_color_block` | 成功 |
| `detect_color_block` | `perception.detect_color_block` | 成功 |
| `capture_evidence` | `perception.capture_photo` | 成功 |
| `pick_color_block` | `manipulation.pick_color_block` | 成功 |
| `reset_arm_home_holding_gripper` | `arm.move_named` | 成功 |
| `post_pick_gripper_state` | `arm.get_state` | 成功 |
| `capture_post_pick_evidence` | `perception.capture_photo` | 成功 |
| `post_pick_verify` | `perception.verify_held_color_block` | 失败，`KERNEL_SYSCALL_TIMEOUT` |

## Pick Result Highlights

`manipulation.pick_color_block` 返回的关键字段：

```text
motion_completed = true
execution_strategy = ik_color_block_pick
arm_position_m = [0.22674, -0.00944, -0.00092]
pregrasp_position_m = [0.22674, -0.00944, 0.03908]
lift_position_m = [0.22674, -0.00944, 0.07908]
pick_pulse = [490, 120, 479, 215, 504]
lift_pulse = [490, 253, 420, 163, 504]
gripper_override_pulse after reset = 650
```

## 讲解时要强调

这轮实验很适合教学用来说明 Agentic OS 的验收边界：

1. 机械动作成功不等于任务成功。
2. app 必须等独立视觉验证 `verify_held_color_block` 通过，才能宣布成功。
3. 当前证据显示物理上很可能已经夹起绿色块，但系统级验收没有通过，所以 Runtime 正确返回失败。
4. 下一步应排查 `verify_held_color_block` 超时原因，而不是继续盲目调 pick offset。
