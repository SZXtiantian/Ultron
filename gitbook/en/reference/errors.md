# Error model

SDK failures raise `AgenticError(code, message, details=None)`. The execution layer and CLI serialize code, message and optional details. A human-readable message alone is not a retry policy.

| Category | Common codes | Meaning |
| --- | --- | --- |
| Configuration/loading | config, not_initialized, app_manifest, app_configuration, app_path | Invalid root, settings or App declaration |
| Model/policy preparation | model_empty_output, model_output_format, model_output_schema, policy | Missing/invalid policy response or rejected syntax |
| Contracts | unknown_capability, unknown_app, arguments, result_contract | Missing operation, invalid input or invalid backend output |
| Lifecycle | busy, task_expired, kernel_unavailable, task_timeout | Busy/expired task or communication/process failure |
| Motion admission | motion_disabled, approval_denied, approval | Motion disabled or approval unavailable/declined |
| Plans/feedback | plan_expired, arm_state_changed, pose_disagreement, ik_unreachable, ik_tolerance | Invalid plan, state mismatch or kinematics failure |
| Hardware | controller_conflict, motion_feedback, motion_fault, ros_unavailable | Competing controller, feedback or ROS transport failure |
| App business state | app_step_order, app_plan_expired, app_observation_expired, app_height | Invalid step, lifetime or business precondition |

This is not an exhaustive list. Interface pages list contract-declared errors; adapters and Apps can return more specific codes.

For motion failures inspect details.stage and command_may_have_been_sent. A true flag or unknown state does not prove the robot stayed still. Inspect physical state before a new action; the system does not automatically retry hardware.
