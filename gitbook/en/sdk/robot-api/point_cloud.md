# sdk.robot.point_cloud

Capture XYZRGB without recognizing objects. Each point is 15 bytes: little-endian float32 XYZ in metres and uint8 RGB. Base mode requires matching hand-eye calibration and uses measured-joint FK. It fails rather than mislabeling sensor coordinates. Trusted Apps can read artifacts; generated policies cannot open files.

## Call

```python
def point_cloud(frame: str = 'sensor') -> Call[PointCloudResult]:
    ...
```

Effect: Capture artifact; no actuator command.

Default operation deadline: 25 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `frame` | `string` | "sensor" | enum=["sensor","base"] |

## Returns

`PointCloudResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `artifact_id` | `string` | all results | pattern="^[0-9a-f]{32}$" |
| `points_path` | `string` | all results | — |
| `metadata_path` | `string` | all results | — |
| `format` | `"xyzrgb_f32_u8_le"` | all results | — |
| `point_count` | `integer` | all results | minimum=1; maximum=1000000 |
| `frame_id` | `string` | all results | — |
| `acquired_at` | `number` | all results | — |
| `physical_pulses` | `object` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.point_cloud(frame="sensor")
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
