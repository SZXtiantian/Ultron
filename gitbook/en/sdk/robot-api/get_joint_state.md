# sdk.robot.get_joint_state

Fresh servo feedback, not the driver command cache. Mapping keys are string joint IDs and values are integer pulses. No force, torque or contact measurement is provided.

## Call

```python
def get_joint_state() -> Call[GetJointStateResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

No parameters.

## Returns

`GetJointStateResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `physical_pulses` | `object` | all results | — |
| `acquired_at` | `number` | all results | — |
| `unit` | `"pulse"` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.get_joint_state()
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
