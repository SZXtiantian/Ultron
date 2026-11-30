# sdk.robot.move

`await sdk.robot.move(distance_m)`，底盘相对位移，米，范围 -10–10。当前只在模拟后端实现；返回 simulated=true、position_m。ROS 后端未提供此能力，不能当作真实导航或行驶接口。

## 调用

```python
def move(distance_m: float) -> Call[MoveResult]:
    ...
```

效果：运动请求；真实动作取决于后端和许可。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `distance_m` | `number` | 必填 | minimum=-10; maximum=10 |

## Returns

`MoveResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean` | 所有返回 | — |
| `position_m` | `number` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.move(distance_m=1.0)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
