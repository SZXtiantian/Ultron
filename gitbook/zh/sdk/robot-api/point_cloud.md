# sdk.robot.point_cloud

`await sdk.robot.point_cloud(frame="sensor")`；frame 仅为 sensor 或 base。获取新鲜 XYZRGB 点云产物，不做颜色、物体或目标判断。base 模式使用实测关节 FK 与配置的手眼矩阵；缺少标定或帧不匹配会失败，不能退回传感器坐标冒充基座坐标。

返回 artifact_id、points_path、metadata_path、format="xyzrgb_f32_u8_le"、point_count、frame_id、acquired_at、physical_pulses、simulated。二进制每点 15 字节：小端 float32 XYZ（米）+ uint8 RGB。受信任 App 可读取产物；受限生成脚本不能打开文件。不能凭产物路径声称已检测到某个物体。模拟返回包含多个颜色表面的合成场景，不是识别结果。

## 调用

```python
def point_cloud(frame: str = 'sensor') -> Call[PointCloudResult]:
    ...
```

效果：采集产物，不发送动作。

默认调用期限：25 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `frame` | `string` | "sensor" | enum=["sensor","base"] |

## Returns

`PointCloudResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `boolean` | 所有返回 | — |
| `artifact_id` | `string` | 所有返回 | pattern="^[0-9a-f]{32}$" |
| `points_path` | `string` | 所有返回 | — |
| `metadata_path` | `string` | 所有返回 | — |
| `format` | `"xyzrgb_f32_u8_le"` | 所有返回 | — |
| `point_count` | `integer` | 所有返回 | minimum=1; maximum=1000000 |
| `frame_id` | `string` | 所有返回 | — |
| `acquired_at` | `number` | 所有返回 | — |
| `physical_pulses` | `object` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.point_cloud(frame="sensor")
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
