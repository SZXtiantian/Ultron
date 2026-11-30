# sdk.robot.status

`await sdk.robot.status()`，无参数。ROS 返回 backend、simulated=false、read_only、nodes、discovery_seconds；mock 返回 backend、simulated=true、position_m。只是节点发现/模拟状态，不是设备健康证明。

## 调用

```python
def status() -> Call[StatusResult]:
    ...
```

效果：查询/计算，不发送动作。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

无参数。

## Returns

`StatusResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `backend` | `"ros" / "mock"` | variant 1, variant 2 | — |
| `simulated` | `boolean` | variant 1, variant 2 | — |
| `read_only` | `true` | variant 1 | — |
| `nodes` | `array[array[string]]` | variant 1 | — |
| `discovery_seconds` | `number` | variant 1 | minimum=0 |
| `position_m` | `number` | variant 2 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.status()
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
