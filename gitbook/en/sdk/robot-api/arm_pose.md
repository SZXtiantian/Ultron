# sdk.robot.arm_pose

Read fresh joint feedback and compute FK. Quaternion ordering is XYZW. This is not an independent external measurement of endpoint pose.

## Call

```python
def arm_pose() -> Call[ArmPoseResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

No parameters.

## Returns

`ArmPoseResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `position_m` | `array[number]` | all results | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `orientation_xyzw` | `array[number]` | all results | minItems=4; maxItems=4 |
| `frame_id` | `string` | all results | — |
| `physical_pulses` | `object` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.arm_pose()
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
