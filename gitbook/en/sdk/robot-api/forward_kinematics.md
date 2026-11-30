# sdk.robot.forward_kinematics

Compute FK from complete joint 1–5 integer pulses without commanding actuators. A gripper value may be present but is not used in arm FK.

## Call

```python
def forward_kinematics(pulses: dict[str, int]) -> Call[ForwardKinematicsResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `pulses` | `object` | required | — |

## Returns

`ForwardKinematicsResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `position_m` | `array[number]` | all results | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `orientation_xyzw` | `array[number]` | all results | minItems=4; maxItems=4 |
| `frame_id` | `string` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    state = await sdk.robot.get_joint_state()
    return await sdk.robot.forward_kinematics(state.physical_pulses)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
