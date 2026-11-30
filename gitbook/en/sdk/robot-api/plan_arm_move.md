# sdk.robot.plan_arm_move

Create an absolute single-use arm plan without actuator motion. It checks joint limits, endpoint workspace and kinematics, not path, collision, velocity or acceleration. The plan is Kernel-local and expires in 30 seconds. Absolute pitch may change; full quaternion preservation is not promised.

## Call

```python
def plan_arm_move(position_m: list[float], pitch_deg: float, duration_s: float = 3.0) -> Call[ArmPlan]:
    ...
```

Effect: Plan/compute; no actuator command.

Default operation deadline: 25 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `position_m` | `array[number]` | required | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `pitch_deg` | `number` | required | minimum=-90; maximum=90 |
| `duration_s` | `number` | 3.0 | minimum=1; maximum=10 |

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
| `orientation_error_deg` | `number` | optional | minimum=0; maximum=3 |
| `position_tolerance_m` | `number` | simulated=false | — |
| `orientation_tolerance_deg` | `number` | optional | — |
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
    return await sdk.robot.plan_arm_move(position_m=[0.20, 0.0, 0.10], pitch_deg=76.0, duration_s=3.0)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
