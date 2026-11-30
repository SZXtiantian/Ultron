# sdk.robot.offset_joint_pulses

`await sdk.robot.offset_joint_pulses(joint_id, delta_pulse, duration_s=3.0)`。joint_id 为整数，delta_pulse 是非零整数，接口范围 -1000–1000；实际目标必须落在该关节配置范围内，不能把接口范围理解为任意增量都可执行。真实运动；在同一个资源锁与 ROS 工作进程内完成读取当前反馈、计算增量、校验和下发。不要自行用历史脉冲算目标。返回与 set_joint_pulses 相同。

当用户明确要求“5 号舵机脉冲增加 100”时可使用该接口；仍可能因工作区或设备限制被拒绝。

## 调用

```python
def offset_joint_pulses(joint_id: int, delta_pulse: int, duration_s: float = 3.0) -> Call[OffsetJointPulsesResult]:
    ...
```

效果：运动请求；真实动作取决于后端和许可。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `joint_id` | `integer` | 必填 | enum=[1,2,3,4,5,10] |
| `delta_pulse` | `integer` | 必填 | minimum=-1000; maximum=1000 |
| `duration_s` | `number` | 3.0 | minimum=0.2; maximum=10 |

## Returns

`OffsetJointPulsesResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `false / true` | simulated=false, simulated=true | — |
| `command_completed` | `boolean` | simulated=false, simulated=true | — |
| `physical_pulses` | `object` | simulated=false | — |
| `step` | `string` | 可选 | — |
| `target_reached` | `boolean` | simulated=false, simulated=true | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.offset_joint_pulses(joint_id=5, delta_pulse=100, duration_s=3.0)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
