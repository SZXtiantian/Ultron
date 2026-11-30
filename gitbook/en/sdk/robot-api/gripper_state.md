# sdk.robot.gripper_state

Normalized opening: 1 means calibrated open, 0 closed. This is not millimetres, force sensing or object detection.

## Call

```python
def gripper_state() -> Call[GripperStateResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

No parameters.

## Returns

`GripperStateResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `opening` | `number` | all results | minimum=0; maximum=1 |
| `pulse` | `integer` | all results | minimum=0; maximum=1000 |
| `acquired_at` | `number` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.gripper_state()
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
