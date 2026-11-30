# sdk.robot.model

Configured limits and units, not a health check. Current joints are 1–5 and gripper 10. Pulse values are device-specific, not angles. Limits and workspace are not a collision model.

## Call

```python
def model() -> Call[ModelResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

No parameters.

## Returns

`ModelResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `base_frame` | `string` | all results | — |
| `joint_ids` | `array[integer]` | all results | — |
| `gripper_id` | `integer` | all results | — |
| `workspace_m` | `array[array[number]]` | all results | minItems=3; maxItems=3 |
| `joint_pulse_limits` | `object` | all results | — |
| `execution_mode` | `"target_duration"` | all results | — |
| `interpolation` | `"controller"` | all results | — |
| `velocity_limits_enforced` | `false` | all results | — |
| `acceleration_limits_enforced` | `false` | all results | — |
| `gripper_open_pulse` | `number` | all results | — |
| `gripper_closed_pulse` | `number` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.model()
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
