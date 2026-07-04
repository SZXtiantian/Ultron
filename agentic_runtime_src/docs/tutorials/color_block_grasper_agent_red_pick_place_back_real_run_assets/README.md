# Red Block Pick And Place Back Real Run

本目录记录 2026-07-01 20:31-20:33 Asia/Shanghai 的红色颜色块真机实验：夹起红色块，然后放回桌面。

## 结论

- 本轮使用 `/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml` 启动 Agentic ROS2 bridge。
- `manipulation.pick_color_block` 成功，真实机械臂完成夹起动作。
- `manipulation.place_color_block` 成功，真实机械臂完成放回动作并打开夹爪。
- 放回后相机图显示红块已经回到桌面，最终落在绿块上方附近。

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
| `runtime/red_pick_place_back_result.json` | Runtime 临时执行脚本原始结果 |
| `runtime/syscalls.jsonl` | 本 session 的 kernel syscall 记录 |
| `logs/sess_3d71afbed3bb_audit.jsonl` | 本 session 的 audit 记录 |
| `rosorin_arm_camera.bridge_profile.used.yaml` | 本轮使用的 bridge profile 备份 |
| `run_summary.json` | 本轮整理后的摘要 |

## 使用的参数来源

```text
/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml
```

SHA256：

```text
72d99f21440451740e2dab6dbabd3b1d9b00f570b45ea48b0182ffd64278e9af
```

## Runtime Skill Sequence

本轮没有直接发布 ROS 控制命令，而是通过 Runtime `SkillExecutor` 逐步调用系统 skill。每一步都经过 Runtime 权限检查、安全检查、资源锁和 audit。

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
arm_position_m = [0.22569, 0.07848, -0.00758]
pregrasp_position_m = [0.22569, 0.07848, 0.03242]
lift_position_m = [0.22569, 0.07848, 0.07242]
pick_pulse = [579, 124, 441, 271, 504]
lift_pulse = [579, 238, 421, 189, 504]
```

## Place Result Highlights

```text
place_target = workspace
released = true
held = false
duration_s = 5.405
bridge_action = /agentic/manipulation/place_color_block
```

## 教学说明

本轮更适合展示“动作链路成功”的闭环：

1. 视觉系统找到红块并生成检测证据。
2. Runtime 通过 `manipulation.pick_color_block` 执行抓取。
3. 抓取后拍照显示红块在夹爪区域。
4. Runtime 再通过 `manipulation.place_color_block` 执行放回。
5. 放回后拍照显示红块已经回到桌面。
