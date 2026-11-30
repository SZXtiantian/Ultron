# sdk.robot.set_joint_pulses

Real motion on ROS. Provide explicit absolute integer targets. The adapter checks fresh feedback, configured joint limits and endpoint workspace, sends one command and checks feedback. No fixed pulse-delta limit, automatic splitting, clipping or retries. duration_s is controller interpolation time, not a peak velocity or acceleration limit. expected_pulses optionally rejects a changed starting state.

## Call

```python
def set_joint_pulses(pulses: dict[str, int], duration_s: float = 3.0, expected_pulses: dict[str, int] | None = None) -> Call[SetJointPulsesResult]:
    ...
```

Effect: Motion request; physical effect depends on backend and permissions.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `pulses` | `object` | required | — |
| `duration_s` | `number` | 3.0 | minimum=0.2; maximum=10 |
| `expected_pulses` | `object` | omitted | — |

## Returns

`SetJointPulsesResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `false / true` | simulated=false, simulated=true | — |
| `command_completed` | `boolean` | simulated=false, simulated=true | — |
| `physical_pulses` | `object` | simulated=false | — |
| `step` | `string` | optional | — |
| `target_reached` | `boolean` | simulated=false, simulated=true | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.set_joint_pulses({"5": 600}, duration_s=3.0)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
