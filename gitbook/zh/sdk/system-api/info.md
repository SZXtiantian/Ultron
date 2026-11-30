# sdk.system.info

- 调用：`await sdk.system.info()`；无参数。
- 用途：查询 Agentic Kernel 所在主机的操作系统、CPU 架构和 Python 版本。
- 返回：platform（如 Linux）、machine（如 aarch64）、python（版本字符串）。
- 只读；不查询磁盘、温度、内存或软件包，不执行命令，不访问文件，也不控制硬件。这些扩展能力目前没有实现。

## 调用

```python
def info() -> Call[InfoResult]:
    ...
```

效果：查询/计算，不发送动作。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

无参数。

## Returns

`InfoResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `platform` | `string` | 所有返回 | — |
| `machine` | `string` | 所有返回 | — |
| `python` | `string` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

```python
async def main(sdk, apps):
    return await sdk.system.info()
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
