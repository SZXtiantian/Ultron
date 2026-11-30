# sdk.robot.transform_points

Transform 1–256 positions using available TF frames. Missing transforms fail. Mock supports its configured mock_base/mock_camera identity transform. The hand-eye transform used by base point-cloud capture need not be present in TF.

## Call

```python
def transform_points(points_m: list[list[float]], source_frame: str, target_frame: str) -> Call[TransformPointsResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `points_m` | `array[array[number]]` | required | minItems=1; maxItems=256 |
| `source_frame` | `string` | required | minLength=1 |
| `target_frame` | `string` | required | minLength=1 |

## Returns

`TransformPointsResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `points_m` | `array[array[number]]` | all results | — |
| `frame_id` | `string` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.transform_points([[0.1, 0.0, 0.1]], source_frame="mock_camera", target_frame="mock_base")
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
