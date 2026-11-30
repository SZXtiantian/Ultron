# sdk.robot.snapshot

`await sdk.robot.snapshot()`，无参数，获取新鲜 RGB 图像并保存产物。真实返回 artifact_id、image_path、metadata_path、image_available=true、分辨率、坐标系、采集时间及 simulated=false。mock 只返回合成帧信息，image_available=false，无照片。路径是机器人上的路径，模型不会因此看到图片。

## 调用

```python
def snapshot() -> Call[SnapshotResult]:
    ...
```

效果：采集产物，不发送动作。

默认调用期限：30 秒；不能延长任务总期限。

## Parameters

无参数。

## Returns

`SnapshotResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean / true` | variant 1, simulated=true | — |
| `image_available` | `true / false` | variant 1, simulated=true | — |
| `artifact_id` | `string` | variant 1 | pattern="^[0-9a-f]{32}$" |
| `image_path` | `string` | variant 1 | — |
| `metadata_path` | `string` | variant 1 | — |
| `width` | `integer` | variant 1 | minimum=1 |
| `height` | `integer` | variant 1 | minimum=1 |
| `frame_id` | `string` | variant 1 | — |
| `topic` | `string` | variant 1 | — |
| `acquired_at` | `number` | variant 1 | — |
| `requested_at` | `number` | variant 1 | — |
| `received_age_s` | `number` | variant 1 | — |
| `encoding` | `"jpeg"` | variant 1 | — |
| `frame` | `string` | simulated=true | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.snapshot()
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
