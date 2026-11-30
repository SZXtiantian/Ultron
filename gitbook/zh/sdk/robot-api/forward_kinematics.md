# sdk.robot.forward_kinematics

`await sdk.robot.forward_kinematics(pulses)`。提供完整 1–5 号关节整数脉冲，计算 position_m、orientation_xyzw、frame_id、simulated，不发送运动命令。可附带当前完整反馈中的 10 号夹爪值，但不参与机械臂 FK。

## 调用

```python
def forward_kinematics(pulses: dict[str, int]) -> Call[ForwardKinematicsResult]:
    ...
```

效果：查询/计算，不发送动作。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `pulses` | `object` | 必填 | — |

## Returns

`ForwardKinematicsResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean` | 所有返回 | — |
| `position_m` | `array[number]` | 所有返回 | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `orientation_xyzw` | `array[number]` | 所有返回 | minItems=4; maxItems=4 |
| `frame_id` | `string` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    state = await sdk.robot.get_joint_state()
    return await sdk.robot.forward_kinematics(state.physical_pulses)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
