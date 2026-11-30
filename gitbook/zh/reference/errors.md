# 错误模型

SDK 失败抛出 `AgenticError(code, message, details=None)`。执行层和 CLI 将错误序列化为 code/message/可选 details。不要只根据自然语言 message 决定是否重试。

| 类别 | 常见 code | 含义 |
| --- | --- | --- |
| 配置/加载 | config, not_initialized, app_manifest, app_configuration, app_path | 根目录、配置或 App 声明无效 |
| 模型/脚本准备 | model_empty_output, model_output_format, model_output_schema, policy | 未得到符合格式的脚本或语法被拒绝 |
| 能力/参数 | unknown_capability, unknown_app, arguments, result_contract | 能力缺失、输入或后端输出不符合契约 |
| 生命周期 | busy, task_expired, kernel_unavailable, task_timeout | 任务占用、到期或通信/进程失败 |
| 运动许可 | motion_disabled, approval_denied, approval | 禁止运动或审批不通过 |
| 计划/反馈 | plan_expired, arm_state_changed, pose_disagreement, ik_unreachable, ik_tolerance | 计划失效、反馈不一致或运动学不满足 |
| 硬件执行 | controller_conflict, motion_feedback, motion_fault, ros_unavailable | 控制器冲突、执行反馈或 ROS 传输异常 |
| App 业务 | app_step_order, app_plan_expired, app_observation_expired, app_height | 步序、时效或业务条件不满足 |

这不是全部错误码的穷举。接口页列出契约声明的主要错误，后端和 App 仍可能返回更具体错误。

出现运动相关失败时，检查 details 的 stage 和 command_may_have_been_sent。后者为 true 或状态未知时不能直接断言机器人完全没动；先核对实际状态。系统不会自动重试硬件。
