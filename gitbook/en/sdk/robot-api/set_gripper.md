# sdk.robot.set_gripper

Real motion on ROS, preserving arm joints. Uses calibrated open/closed pulses. command_completed does not prove grasp success; an object may prevent target_reached. The App must interpret feedback for its own goal.

## Call

```python
def set_gripper(opening: float, duration_s: float = 0.8, expected_pulses: dict[str, int] | None = None) -> Call[SetGripperResult]:
    ...
```

Effect: Motion request; physical effect depends on backend and permissions.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `opening` | `number` | required | minimum=0; maximum=1 |
| `duration_s` | `number` | 0.8 | minimum=0.2; maximum=10 |
| `expected_pulses` | `object` | omitted | — |

## Returns

`SetGripperResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `opening` | `number` | all results | minimum=0; maximum=1 |
| `pulse` | `integer` | all results | minimum=0; maximum=1000 |
| `acquired_at` | `number` | all results | — |
| `command_completed` | `boolean` | all results | — |
| `target_reached` | `boolean` | all results | — |
| `physical_pulses` | `object` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.set_gripper(opening=1.0, duration_s=0.8)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
