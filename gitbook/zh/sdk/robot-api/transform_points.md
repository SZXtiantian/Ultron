# sdk.robot.transform_points

`await sdk.robot.transform_points(points_m, source_frame, target_frame)`。1–256 个三维米制坐标，通过已有 TF 变换到目标坐标系，返回 points_m、frame_id、simulated。变换不存在就失败，不猜矩阵或帧名；同帧可直接返回。mock 仅配置 mock_base/mock_camera 的合成恒等变换。当前手眼基座变换由 point_cloud(frame="base") 单独处理，不保证所有此类帧都出现在 TF 树中。

## 调用

```python
def transform_points(points_m: list[list[float]], source_frame: str, target_frame: str) -> Call[TransformPointsResult]:
    ...
```

效果：查询/计算，不发送动作。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `points_m` | `array[array[number]]` | 必填 | minItems=1; maxItems=256 |
| `source_frame` | `string` | 必填 | minLength=1 |
| `target_frame` | `string` | 必填 | minLength=1 |

## Returns

`TransformPointsResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean` | 所有返回 | — |
| `points_m` | `array[array[number]]` | 所有返回 | — |
| `frame_id` | `string` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.transform_points([[0.1, 0.0, 0.1]], source_frame="mock_camera", target_frame="mock_base")
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
