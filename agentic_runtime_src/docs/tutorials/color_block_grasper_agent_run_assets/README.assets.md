# color_block_grasper_agent run assets

本文件夹由安全运行和本地绘图生成。真实 ROS2 bridge 被故意禁用，因此没有真实相机/机械臂证据图片。

## Images

- `images/00_app_run_summary_screenshot.png`
- `images/01_agentic_os_layers.png`
- `images/02_boundary_wrong_vs_right.png`
- `images/03_app_directory_structure.png`
- `images/04_development_timeline.png`
- `images/05_user_task_to_json_plan.png`
- `images/06_manifest_permissions.png`
- `images/07_fixed_state_machine.png`
- `images/08_system_skill_call_chain.png`
- `images/09_skill_bridge_mapping.png`
- `images/10_detect_ros2_inputs.png`
- `images/11_lab_color_pipeline.png`
- `images/12_roi_filter.png`
- `images/13_depth_projection_formula.png`
- `images/14_detection_json_card.png`
- `images/15_visual_centering.png`
- `images/16_centering_pulse_formula.png`
- `images/17_pick_prechecks.png`
- `images/18_camera_to_arm_transform.png`
- `images/19_grasp_points.png`
- `images/20_ik_service.png`
- `images/21_servo_motion_timeline.png`
- `images/22_motion_success_vs_verified.png`
- `images/23_gripper_roi_verification.png`
- `images/24_held_verification_conditions.png`
- `images/25_place_or_hold.png`
- `images/26_memory_storage_audit.png`
- `images/27_structured_error_card.png`
- `images/28_test_pyramid.png`
- `images/29_common_mistakes.png`
- `images/30_final_mindmap.png`
- `images/_contact_sheet.png`

## Run outputs
- `app_run_summary.safe.json`
- `app_run_result.safe.json`
- `bridge_calls.safe.json`
- `runtime_config.safe.yaml`

## Runtime artifacts

Safe run session:

```text
session_id: sess_ed9e54a8b0ff
status: failed
error_code: UNVERIFIED_REAL_DEPENDENCY
reason: robot.get_state did not verify a real robot state backend
```

Generated runtime files:

- `runtime_run/sessions/sess_ed9e54a8b0ff/session.json`
- `runtime_run/sessions/sess_ed9e54a8b0ff/syscalls.jsonl`
- `runtime_run/audit/audit.jsonl`
- `runtime_run/reports/report.jsonl`
- `runtime_run/storage/color_block_grasper_agent/sess_ed9e54a8b0ff_start.json`
- `runtime_run/storage/color_block_grasper_agent/sess_ed9e54a8b0ff_result.json`
