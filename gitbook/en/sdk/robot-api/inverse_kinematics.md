# sdk.robot.inverse_kinematics

Compute position-plus-pitch IK in the configured base frame, not arbitrary six-degree-of-freedom pose IK. FK checks position within 3 mm and pitch within 3 degrees, preserving the wrist pulse. An IK result is not motion approval or a collision-safe trajectory.

## Call

```python
def inverse_kinematics(position_m: list[float], pitch_deg: float) -> Call[InverseKinematicsResult]:
    ...
```

Effect: Plan/compute; no actuator command.

Default operation deadline: 25 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `position_m` | `array[number]` | required | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `pitch_deg` | `number` | required | minimum=-90; maximum=90 |

## Returns

`InverseKinematicsResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `pulses` | `object` | all results | — |
| `initial_pulses` | `object` | all results | — |
| `target_position_m` | `array[number]` | all results | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `predicted_position_m` | `array[number]` | all results | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `frame_id` | `string` | all results | — |
| `pitch_deg` | `number` | all results | — |
| `pitch_error_deg` | `number` | optional | minimum=0; maximum=3 |
| `collision_checked` | `boolean` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.inverse_kinematics(position_m=[0.20, 0.0, 0.10], pitch_deg=76.0)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
