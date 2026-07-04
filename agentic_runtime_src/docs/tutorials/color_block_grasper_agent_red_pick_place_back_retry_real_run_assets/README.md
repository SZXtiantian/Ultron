# Red Block Pick And Place Back Retry Real Run

本目录记录 2026-07-01 21:38-21:39 Asia/Shanghai 的红色颜色块真机实验：夹起红色块，然后放回桌面。

## 结论

- 本轮使用 `/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml` 启动 Agentic ROS2 bridge。
- Runtime `SkillExecutor` 顺序调用系统 skill；没有直接发布 ROS 控制命令。
- `manipulation.pick_color_block` 成功，真实机械臂完成红块夹起动作。
- `manipulation.place_color_block` 成功，真实机械臂完成放回动作并打开夹爪。
- 抓后图显示红块位于夹爪下方区域；放回后图显示红块已回到桌面。

## 关键文件

| 文件 | 内容 |
| --- | --- |
| `images/_contact_sheet.png` | 本轮相机证据总览 |
| `images/00_precheck_camera_view.png` | 运行前相机画面 |
| `images/01_center_red_block_debug.png` | 红块视觉居中调试图 |
| `images/02_detect_red_block_debug.png` | 红块检测调试图 |
| `images/03_before_pick_evidence.png` | 抓取前证据照片 |
| `images/04_after_pick_evidence.png` | 抓取后证据照片 |
| `images/05_after_place_evidence.png` | 放回后证据照片 |
| `runtime/red_pick_place_back_retry_result.json` | Runtime skill 链路原始结果 |
| `runtime/session.json` | 本轮 session 记录 |
| `runtime/syscalls.jsonl` | 本轮 kernel syscall 记录 |
| `logs/sess_480903551c41_audit.jsonl` | 本轮 audit 记录 |
| `rosorin_arm_camera.bridge_profile.used.yaml` | 本轮使用的 bridge profile 备份 |
| `run_summary.json` | 结构化摘要 |

## 使用的参数来源

```text
/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml
```

SHA256：

```text
72d99f21440451740e2dab6dbabd3b1d9b00f570b45ea48b0182ffd64278e9af
```

放回目标：

```text
place_target = workspace
```

## Runtime Skill Sequence

| Step | Skill | Result |
| --- | --- | --- |
| 0 | `perception.capture_photo` | 成功，precheck |
| 1 | `robot.get_state` | 成功 |
| 2 | `arm.get_state` | 成功 |
| 3 | `arm.move_named` | 成功，回 `arm_home` |
| 4 | `perception.center_color_block` | 成功，红块居中 |
| 5 | `perception.detect_color_block` | 成功，检测红块 |
| 6 | `perception.capture_photo` | 成功，抓取前证据 |
| 7 | `manipulation.pick_color_block` | 成功，夹起红块 |
| 8 | `arm.move_named` | 成功，夹持状态回 `arm_home` |
| 9 | `perception.capture_photo` | 成功，抓取后证据 |
| 10 | `manipulation.place_color_block` | 成功，放回桌面 |
| 11 | `perception.capture_photo` | 成功，放回后证据 |

## Pick Result Highlights

```text
motion_completed = true
execution_strategy = ik_color_block_pick
arm_position_m = [0.25122, -0.0019, -0.00276]
pregrasp_position_m = [0.25122, -0.0019, 0.03724]
lift_position_m = [0.25122, -0.0019, 0.07724]
pick_pulse = [498, 105, 481, 267, 504]
lift_pulse = [498, 225, 446, 195, 504]
gripper_closed_verified = true
```

## Place Result Highlights

```text
place_target = workspace
released = true
held = false
duration_s = 5.405
bridge_action = /agentic/manipulation/place_color_block
```

## 说明

本轮为了完成用户指定的两个物理动作，使用 Runtime skill 链路直接执行：

```text
detect red -> pick red -> place red at workspace
```

这不同于 `color_block_grasper_agent` 的完整 app 流程。完整 app 会在 pick 后先调用 `perception.verify_held_color_block` 做独立夹持验证，验证通过后才继续 place。本轮专门验证“夹起”和“放回”两个动作，因此跳过了完整 app 的 post-pick 验证门，但仍通过 Runtime 的权限、安全、资源锁、audit 和 ROS2 bridge 执行。
