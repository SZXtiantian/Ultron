# sdk.robot.model

`await sdk.robot.model()`，无参数，只读配置的硬件模型。返回 base_frame、joint_ids、gripper_id、workspace_m、joint_pulse_limits、gripper_open_pulse、gripper_closed_pulse、simulated，以及 execution_mode="target_duration"、interpolation="controller"、velocity_limits_enforced=false、acceleration_limits_enforced=false。当前硬件为 1–5 号机械臂、10 号夹爪，脉冲接口是平台相关能力，不可当成角度或米。joint_pulse_limits 是各关节的配置命令范围，不是经过碰撞认证的安全范围；工作区范围也不是碰撞模型。

## 调用

```python
def model() -> Call[ModelResult]:
    ...
```

效果：查询/计算，不发送动作。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

无参数。

## Returns

`ModelResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean` | 所有返回 | — |
| `base_frame` | `string` | 所有返回 | — |
| `joint_ids` | `array[integer]` | 所有返回 | — |
| `gripper_id` | `integer` | 所有返回 | — |
| `workspace_m` | `array[array[number]]` | 所有返回 | minItems=3; maxItems=3 |
| `joint_pulse_limits` | `object` | 所有返回 | — |
| `execution_mode` | `"target_duration"` | 所有返回 | — |
| `interpolation` | `"controller"` | 所有返回 | — |
| `velocity_limits_enforced` | `false` | 所有返回 | — |
| `acceleration_limits_enforced` | `false` | 所有返回 | — |
| `gripper_open_pulse` | `number` | 所有返回 | — |
| `gripper_closed_pulse` | `number` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.model()
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
