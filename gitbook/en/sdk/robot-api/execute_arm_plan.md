# sdk.robot.execute_arm_plan

Execute a fresh absolute/relative plan with real motion on ROS. Recheck expiry, feedback and competing controllers/publishers. Controller joint interpolation does not guarantee a straight endpoint path. No collision checking or automatic recovery/replanning. Completion is not proof of business task success.

## Call

```python
def execute_arm_plan(plan_id: str) -> Call[ExecuteArmPlanResult]:
    ...
```

Effect: Motion request; physical effect depends on backend and permissions.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `plan_id` | `string` | required | pattern="^[0-9a-f]{32}$" |

## Returns

`ExecuteArmPlanResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `false / true` | simulated=false, simulated=true | — |
| `command_completed` | `boolean` | simulated=false, simulated=true | — |
| `physical_pulses` | `object` | simulated=false | — |
| `step` | `string` | optional | — |
| `target_reached` | `boolean` | optional | — |
| `plan_id` | `string` | simulated=false, simulated=true | pattern="^[0-9a-f]{32}$" |
| `frame_id` | `string` | simulated=false, simulated=true | — |
| `delta_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `target_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `gripper_preserved` | `boolean` | simulated=false, simulated=true | — |
| `collision_checked` | `boolean` | simulated=false, simulated=true | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    plan = await sdk.robot.plan_relative_move(dz_m=0.02)
    return await sdk.robot.execute_arm_plan(plan.id)
```

## Errors

Contract-declared common and primary errors: `approval_denied`, `arguments`, `arm_state_changed`, `backend_error`, `cancelled`, `controller_conflict`, `motion_disabled`, `motion_fault`, `motion_feedback`, `plan_expired`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)
