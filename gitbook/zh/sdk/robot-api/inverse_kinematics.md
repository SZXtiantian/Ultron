# sdk.robot.inverse_kinematics

`await sdk.robot.inverse_kinematics(position_m, pitch_deg)`。基座坐标目标，米；俯仰角单位度，-90–90。当前设备仅支持位置加俯仰约束，不是任意六自由度位姿 IK。只计算并用 FK 检查结果，返回 pulses、initial_pulses、target_position_m、predicted_position_m、frame_id、pitch_deg、pitch_error_deg、collision_checked=false、simulated。

位置预测误差最多 3 毫米，俯仰误差最多 3 度，保持当前腕关节脉冲。IK 解不是运动许可，不保证轨迹或碰撞安全；不得绕过关节控制接口直接发布脉冲。

## 调用

```python
def inverse_kinematics(position_m: list[float], pitch_deg: float) -> Call[InverseKinematicsResult]:
    ...
```

效果：规划/计算，不发送动作。

默认调用期限：25 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `position_m` | `array[number]` | 必填 | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `pitch_deg` | `number` | 必填 | minimum=-90; maximum=90 |

## Returns

`InverseKinematicsResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean` | 所有返回 | — |
| `pulses` | `object` | 所有返回 | — |
| `initial_pulses` | `object` | 所有返回 | — |
| `target_position_m` | `array[number]` | 所有返回 | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `predicted_position_m` | `array[number]` | 所有返回 | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `frame_id` | `string` | 所有返回 | — |
| `pitch_deg` | `number` | 所有返回 | — |
| `pitch_error_deg` | `number` | 可选 | minimum=0; maximum=3 |
| `collision_checked` | `boolean` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.inverse_kinematics(position_m=[0.20, 0.0, 0.10], pitch_deg=76.0)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
