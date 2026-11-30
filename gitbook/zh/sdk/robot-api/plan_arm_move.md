# sdk.robot.plan_arm_move

`await sdk.robot.plan_arm_move(position_m, pitch_deg, duration_s=3.0)`。计算一个基座系绝对目标的短时单次运动计划，不移动。duration_s 为 1–10 秒。检查 IK/FK、起点/终点工作区、目标关节范围与物理状态。

返回 id、kind="absolute"、起点/目标/预测、delta_m、frame_id、initial_pulses、pulses、duration_s、有效期、gripper_preserved、collision_checked、simulated；仅真实后端要求完整预测字段。绝对/相对计划均返回 execution_mode="target_duration"、interpolation="controller" 和 checked_constraints：joint_limits/endpoint_workspace/kinematics 为 true，path/collision/velocity/acceleration 为 false。false 表示未检查，不是检查后失败；计划没有完整路径或速度/加速度保证。使用 execute_arm_plan 执行。绝对目标允许改变俯仰，不声称保持原有完整四元数姿态。

## 调用

```python
def plan_arm_move(position_m: list[float], pitch_deg: float, duration_s: float = 3.0) -> Call[ArmPlan]:
    ...
```

效果：规划/计算，不发送动作。

默认调用期限：25 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `position_m` | `array[number]` | 必填 | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `pitch_deg` | `number` | 必填 | minimum=-90; maximum=90 |
| `duration_s` | `number` | 3.0 | minimum=1; maximum=10 |

## Returns

`ArmPlan`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `false / true` | simulated=false, simulated=true | — |
| `id` | `string` | simulated=false, simulated=true | pattern="^[0-9a-f]{32}$" |
| `created_at` | `number` | simulated=false, simulated=true | — |
| `expires_at` | `number` | simulated=false, simulated=true | — |
| `valid_for_s` | `number` | simulated=false, simulated=true | — |
| `start_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `target_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `delta_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `frame_id` | `string` | simulated=false, simulated=true | — |
| `duration_s` | `number` | simulated=false, simulated=true | minimum=1; maximum=10 |
| `gripper_preserved` | `boolean` | simulated=false, simulated=true | — |
| `collision_checked` | `boolean` | simulated=false, simulated=true | — |
| `execution_mode` | `"target_duration"` | simulated=false, simulated=true | — |
| `interpolation` | `"controller"` | simulated=false, simulated=true | — |
| `checked_constraints` | `object` | simulated=false, simulated=true | — |
| `predicted_position_m` | `array[number]` | simulated=false | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `orientation_error_deg` | `number` | 可选 | minimum=0; maximum=3 |
| `position_tolerance_m` | `number` | simulated=false | — |
| `orientation_tolerance_deg` | `number` | 可选 | — |
| `initial_pulses` | `object` | simulated=false | — |
| `pulses` | `object` | simulated=false | — |
| `kind` | `string` | 可选 | — |
| `pitch_deg` | `number` | 可选 | minimum=-90; maximum=90 |
| `pitch_error_deg` | `number` | 可选 | minimum=0; maximum=3 |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.plan_arm_move(position_m=[0.20, 0.0, 0.10], pitch_deg=76.0, duration_s=3.0)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
