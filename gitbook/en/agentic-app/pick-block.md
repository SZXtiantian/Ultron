# Color block picking

## Workflow

`pick_block` accepts red, green, blue and yellow. It reads the hardware model, captures one RGB frame and one XYZRGB point cloud, then applies App-local color thresholds, clustering and unique-target selection. RGB and depth are acquired separately, not guaranteed to share an exposure.

It derives approach and descent positions and prechecks both before opening the gripper. Execution proceeds through open, pregrasp, descend and close, skipping open if already open. No further image/cloud capture occurs; feedback is read and each motion receives a fresh single-use SDK plan.

The target must remain stationary after localization. Default observation lifetime is 120 seconds. Expiry stops the workflow rather than recapturing automatically. Initial prechecks do not certify a full path or collision safety.

## Parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| `color` | required | red / green / blue / yellow |
| `mode` | execute | plan / execute / status / step / recover / refine_height |
| `plan_id` | None | App plan ID, distinct from an SDK arm plan |
| `step` | None | Explicit next step for step mode |
| `downward_m` | None | Additional descent in metres for refine_height |

## Modes

| Mode | Behavior | Actuator motion |
| --- | --- | --- |
| plan | Sense, localize, precheck targets and save an App plan | No |
| execute | Create a plan and execute the whole sequence | Yes |
| status | Load an explicit App plan | No |
| step | Execute only the specified next step; no skips or repeats | Yes |
| recover | Explicitly restore recorded observation joints, preserving gripper | Yes |
| refine_height | Amend descent and insert a pending descend step before close | No; a later step executes it |

Additional descent requires `0 < downward_m <= 0.02`, with total grasp depth at most 0.04 metres. Do not guess a displacement from vague language.

## State and results

State lives at `var/data/apps/pick_block/<id>.json`. App plans can be loaded for at most ten minutes, without extending observation validity. Motion is marked pending before dispatch and fault on failure; it never automatically resumes, releases or returns home. SDK arm plans independently expire after 30 seconds and are single-use.

`status="grip_sequence_completed"` means the closing sequence ended. `lifted=false`, `placed=false` and `grasp_verified=false` explicitly exclude lift, placement and independent grasp verification. Do not report that an object was successfully lifted.

```python
async def main(sdk, apps):
    return await apps.run("pick_block", color="red", mode="plan")
```

See [App configuration](app-manifest.md) for defaults and overrides.
