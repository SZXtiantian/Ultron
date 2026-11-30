# sdk.robot.offset_joint_pulses

Real motion on ROS. Read feedback, derive a nonzero pulse increment and dispatch under one resource lease. The target must fit configured limits; the input increment range does not guarantee feasibility. Do not calculate the target from stale history.

## Call

```python
def offset_joint_pulses(joint_id: int, delta_pulse: int, duration_s: float = 3.0) -> Call[OffsetJointPulsesResult]:
    ...
```

Effect: Motion request; physical effect depends on backend and permissions.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `joint_id` | `integer` | required | enum=[1,2,3,4,5,10] |
| `delta_pulse` | `integer` | required | minimum=-1000; maximum=1000 |
| `duration_s` | `number` | 3.0 | minimum=0.2; maximum=10 |

## Returns

`OffsetJointPulsesResult`; fields follow the success contract.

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
    return await sdk.robot.offset_joint_pulses(joint_id=5, delta_pulse=100, duration_s=3.0)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
