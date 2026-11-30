# sdk.robot.set_joint_pulses

`await sdk.robot.set_joint_pulses(pulses, duration_s=3.0, expected_pulses=None)`。指定一个或多个舵机的绝对整数脉冲目标，如 {"5":600}；目标必须由本轮用户要求或确定性计算明确给出。duration_s 为 0.2–10 秒。expected_pulses 可提供之前的实测参考，状态变化超过容差则拒绝。

真实运动。后端持有资源锁，读取反馈、检查 ID、各关节配置脉冲范围和起点/目标 FK 工作区，再下发一次并检查反馈。目标不受固定的单次脉冲差值限制；夹爪仍受开合标定范围限制。duration_s 原样传给控制器，由控制器进行插补，不由 Agentic 拆成多次命令。时长不是峰值速度或加速度约束，当前不支持 speed/acceleration 参数。返回 command_completed、target_reached、physical_pulses、step、simulated。不自动分段、裁剪目标、改用其他接口或重试。

## 调用

```python
def set_joint_pulses(pulses: dict[str, int], duration_s: float = 3.0, expected_pulses: dict[str, int] | None = None) -> Call[SetJointPulsesResult]:
    ...
```

效果：运动请求；真实动作取决于后端和许可。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `pulses` | `object` | 必填 | — |
| `duration_s` | `number` | 3.0 | minimum=0.2; maximum=10 |
| `expected_pulses` | `object` | 省略 | — |

## Returns

`SetJointPulsesResult`；字段以成功返回契约为准。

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
    return await sdk.robot.set_joint_pulses({"5": 600}, duration_s=3.0)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
