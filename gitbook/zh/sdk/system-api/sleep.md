# sdk.system.sleep

- 调用：`await sdk.system.sleep(seconds)`；需要显式调用期限时，使用 `handle = await sdk.submit(sdk.system.sleep(seconds), timeout=seconds+5)`，再 `await sdk.wait(handle)`。
- seconds 是 0 至 3600 的有限数值，单位秒，不接受布尔值。使用单调时钟等待，经过 Kernel 调度但不占用设备资源，不阻塞其他独立调用；受任务总期限和调用超时约束。
- 返回 requested_seconds、elapsed_seconds 和 clock="monotonic"。表示等待指定时长，不保证硬实时触发，也不保证两次传感器曝光时间恰好相差该时长；采集与调度还有额外耗时。
- 组合任务需要在两次操作之间暂停时，可以把该调用放在两者之间。无需导入 asyncio 或 time。

## 调用

```python
def sleep(seconds: float) -> Call[SleepResult]:
    ...
```

效果：等待，不发送动作。

默认调用期限：seconds + 5 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `seconds` | `number` | 必填 | minimum=0; maximum=3600 |

## Returns

`SleepResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `requested_seconds` | `number` | 所有返回 | minimum=0; maximum=3600 |
| `elapsed_seconds` | `number` | 所有返回 | minimum=0 |
| `clock` | `"monotonic"` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

```python
async def main(sdk, apps):
    first = await sdk.robot.snapshot()
    delay = await sdk.system.sleep(5)
    second = await sdk.robot.snapshot()
    return {"first": first, "delay": delay, "second": second}
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
