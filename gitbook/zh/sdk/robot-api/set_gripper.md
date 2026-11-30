# sdk.robot.set_gripper

`await sdk.robot.set_gripper(opening, duration_s=0.8, expected_pulses=None)`。opening 为 0–1，duration_s 为 0.2–10 秒，真实动作。保持机械臂关节不动，使用设备的开合脉冲标定。返回 opening、pulse、acquired_at、physical_pulses、command_completed、target_reached、simulated。

command_completed 表示指令发送并等待反馈；夹爪可能被物体阻挡，target_reached=false 会作为事实返回，不自动判断抓住物体。应用必须根据自己的目标检查结果；不应因命令完成就报告抓取成功。

## 调用

```python
def set_gripper(opening: float, duration_s: float = 0.8, expected_pulses: dict[str, int] | None = None) -> Call[SetGripperResult]:
    ...
```

效果：运动请求；真实动作取决于后端和许可。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `opening` | `number` | 必填 | minimum=0; maximum=1 |
| `duration_s` | `number` | 0.8 | minimum=0.2; maximum=10 |
| `expected_pulses` | `object` | 省略 | — |

## Returns

`SetGripperResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean` | 所有返回 | — |
| `opening` | `number` | 所有返回 | minimum=0; maximum=1 |
| `pulse` | `integer` | 所有返回 | minimum=0; maximum=1000 |
| `acquired_at` | `number` | 所有返回 | — |
| `command_completed` | `boolean` | 所有返回 | — |
| `target_reached` | `boolean` | 所有返回 | — |
| `physical_pulses` | `object` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.set_gripper(opening=1.0, duration_s=0.8)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
