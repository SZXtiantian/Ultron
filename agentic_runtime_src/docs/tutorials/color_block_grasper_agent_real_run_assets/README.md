# color_block_grasper_agent 真机运行证据

本文件夹保存一次真实机器人运行 `color_block_grasper_agent` 后，从相机和 Runtime 日志中收集到的证据。

运行时间：2026-07-01 15:05:34 至 15:06:41（Asia/Shanghai）
Session：`sess_db0449a08ca2`
任务文本：`把红色颜色块夹起来，保持夹住。`
结果：`failed`
错误码：`COLOR_BLOCK_PICK_VERIFICATION_FAILED`

重要结论：这次不是没有跑。App 已通过 Runtime 调用了真实系统 skill，完成了 readiness、`arm_home`、视觉对中、红块检测、抓取前拍照、`manipulation.pick_color_block`、回 `arm_home`、抓取后拍照。但最后的 `perception.verify_held_color_block` 没有在配置的夹爪 held ROI 里检测到红色块，所以 app 按安全逻辑没有宣布抓取成功。

## 图片索引

| 文件 | 含义 |
| --- | --- |
| `images/_contact_sheet.png` | 六张关键图的总览 |
| `images/00_precheck_camera_view.png` | 启动 app 前的相机预检图 |
| `images/01_center_color_block_debug.png` | `perception.center_color_block` 的对中 debug 图 |
| `images/02_detect_color_block_debug.png` | `perception.detect_color_block` 的红块检测 debug 图 |
| `images/03_pre_pick_evidence.png` | 抓取前证据照片 |
| `images/04_post_pick_evidence.png` | 抓取后证据照片 |
| `images/05_post_pick_held_verify_debug.png` | 抓取后 held verification debug 图，标记为 `NOT_VERIFIED` |

## 结构化记录

| 路径 | 内容 |
| --- | --- |
| `real_run_result.json` | 本次执行脚本保存的完整结果 envelope |
| `runtime/sess_db0449a08ca2_start.json` | App 开始记录 |
| `runtime/sess_db0449a08ca2_result.json` | App 持久化的结果 |
| `runtime/session.json` | Runtime session 记录 |
| `runtime/syscalls.jsonl` | 本次 session 的 syscall 记录 |
| `logs/audit_tail_after_run.jsonl` | 运行后截取的 audit tail |
| `logs/ros_graph_after_run.txt` | 运行后 ROS graph 快照 |
| `metadata/*.json` | 各图片对应的相机 topic、时间戳、检测结果或验证结果 |

## 本次关键步骤结果

| 步骤 | skill | 结果 |
| --- | --- | --- |
| readiness | `robot.get_state`, `arm.get_state` | 成功 |
| 准备姿态 | `arm.move_named arm_home` | 成功 |
| 视觉对中 | `perception.center_color_block` | 成功，7 次迭代后居中 |
| 红块检测 | `perception.detect_color_block` | 成功，检测到 red block |
| 抓取前证据 | `perception.capture_photo` | 成功 |
| 抓取动作 | `manipulation.pick_color_block` | 成功返回，真实机械臂动作已执行 |
| 回 home 保持夹爪 | `arm.move_named arm_home` | 成功 |
| 抓取后证据 | `perception.capture_photo` | 成功 |
| 抓取后验证 | `perception.verify_held_color_block` | 失败：`red block was not detected in the configured gripper-held ROI.` |

## 备注

本次 LLM 计划由 Runtime-owned `llm_chat` facade 注入的确定性计划产生，用于避免外部 LLM 不稳定影响真机复现实验。机器人动作、相机采集、安全检查、资源锁、审计和证据落盘仍走真实 Agentic Runtime + ROS2 bridge + 系统 skill 链路。
