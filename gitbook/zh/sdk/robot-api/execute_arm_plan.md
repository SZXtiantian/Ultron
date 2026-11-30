# sdk.robot.execute_arm_plan

`await sdk.robot.execute_arm_plan(plan_id)`，执行上述绝对或相对计划，真实运动。执行前再检查时效、参考关节、控制器和发布者冲突。返回 plan_id、command_completed、target_reached、physical_pulses、target_position_m、delta_m、frame_id、gripper_preserved、collision_checked=false、simulated。采用关节插补，不保证末端沿直线；无碰撞规划。失败停止，不自动回退或重新规划。

## 调用

```python
def execute_arm_plan(plan_id: str) -> Call[ExecuteArmPlanResult]:
    ...
```

效果：运动请求；真实动作取决于后端和许可。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `plan_id` | `string` | 必填 | pattern="^[0-9a-f]{32}$" |

## Returns

`ExecuteArmPlanResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `false / true` | simulated=false, simulated=true | — |
| `command_completed` | `boolean` | simulated=false, simulated=true | — |
| `physical_pulses` | `object` | simulated=false | — |
| `step` | `string` | 可选 | — |
| `target_reached` | `boolean` | 可选 | — |
| `plan_id` | `string` | simulated=false, simulated=true | pattern="^[0-9a-f]{32}$" |
| `frame_id` | `string` | simulated=false, simulated=true | — |
| `delta_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `target_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `gripper_preserved` | `boolean` | simulated=false, simulated=true | — |
| `collision_checked` | `boolean` | simulated=false, simulated=true | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    plan = await sdk.robot.plan_relative_move(dz_m=0.02)
    return await sdk.robot.execute_arm_plan(plan.id)
```

## Errors

契约声明的通用及主要错误：`approval_denied`, `arguments`, `arm_state_changed`, `backend_error`, `cancelled`, `controller_conflict`, `motion_disabled`, `motion_fault`, `motion_feedback`, `plan_expired`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
