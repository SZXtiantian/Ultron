# sdk.robot.plan_relative_move

Plan a base-frame translation of nonzero length up to 0.05 m. +Z is upward, not image direction. Real implementation preserves wrist and checks full orientation within 3 degrees and position within 3 mm. Ask for numeric displacement if vague. Plans expire after 30 seconds, are Kernel-local and single-use.

## Call

```python
def plan_relative_move(dx_m: float = 0.0, dy_m: float = 0.0, dz_m: float = 0.0, duration_s: float = 3.0, frame: str = 'base') -> Call[ArmPlan]:
    ...
```

Effect: Plan/compute; no actuator command.

Default operation deadline: 25 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `dx_m` | `number` | 0.0 | minimum=-0.05; maximum=0.05 |
| `dy_m` | `number` | 0.0 | minimum=-0.05; maximum=0.05 |
| `dz_m` | `number` | 0.0 | minimum=-0.05; maximum=0.05 |
| `duration_s` | `number` | 3.0 | minimum=1; maximum=10 |
| `frame` | `string` | "base" | enum=["base"] |

## Returns

`ArmPlan`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `false / true` | simulated=false, simulated=true | — |
| `id` | `string` | simulated=false, simulated=true | pattern="^[0-9a-f]{32}$" |
| `created_at` | `number` | simulated=false, simulated=true | — |
| `expires_at` | `number` | simulated=false, simulated=true | — |
| `valid_for_s` | `number` | simulated=false, simulated=true | — |
| `start_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `target_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `delta_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `frame_id` | `string` | simulated=false, simulated=true | — |
| `duration_s` | `number` | simulated=false, simulated=true | minimum=1; maximum=10 |
| `gripper_preserved` | `boolean` | simulated=false, simulated=true | — |
| `collision_checked` | `boolean` | simulated=false, simulated=true | — |
| `execution_mode` | `"target_duration"` | simulated=false, simulated=true | — |
| `interpolation` | `"controller"` | simulated=false, simulated=true | — |
| `checked_constraints` | `object` | simulated=false, simulated=true | — |
| `predicted_position_m` | `array[number]` | simulated=false | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `orientation_error_deg` | `number` | simulated=false | minimum=0; maximum=3 |
| `position_tolerance_m` | `number` | simulated=false | — |
| `orientation_tolerance_deg` | `number` | simulated=false | — |
| `initial_pulses` | `object` | simulated=false | — |
| `pulses` | `object` | simulated=false | — |
| `kind` | `string` | optional | — |
| `pitch_deg` | `number` | optional | minimum=-90; maximum=90 |
| `pitch_error_deg` | `number` | optional | minimum=0; maximum=3 |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.plan_relative_move(dz_m=0.02, duration_s=3.0)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `ik_tolerance`, `ik_unreachable`, `motion_fault`, `plan_limit`, `pose_disagreement`, `result_contract`, `timeout`, `unknown_capability`, `workspace`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
