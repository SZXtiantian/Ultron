# Permissions, execution boundaries and audit

## Motion admission

```toml
[robot]
backend = "ros"
allow_motion = false
require_motion_confirmation = true
```

`allow_motion=false` rejects motion operations. With motion enabled, `require_motion_confirmation=true` requires operator approval per operation. Setting it to false skips prompts according to user configuration and records `auto_approved`. The model and generated policy cannot approve themselves or change these settings.

Approval waits at most 120 seconds, subject to an earlier total task deadline. It occurs before resource acquisition; execution checks state again. The catalog's actual `motion` flag determines treatment of synthetic capabilities.

## Planning and feedback

Arm planning checks configured joint ranges, endpoint workspace, kinematics and reference feedback. It does not perform path, collision, velocity or acceleration checks. `duration_s` is passed to controller interpolation, not enforced as a peak-speed limit. There is no fixed 150-pulse increment limit and targets are not automatically split into commands.

SDK arm plans are Kernel-local, single-use and expire after 30 seconds. Execution checks feedback changes and competing controllers/publishers. Failures do not trigger automatic recovery, retries or gripper release.

## Interpreting results

- `simulated=true`: synthetic evidence, not hardware acceptance.
- `command_completed`: command processing completed, not proof of task success.
- `target_reached`: target feedback, not proof of grasping an object.
- `collision_checked=false`: collision checking was not performed.
- FK/IK positions are computed; joint feedback is not an independent endpoint measurement.

Cancelling a Python call or stopping the Kernel cannot guarantee retraction of a command already sent. No general emergency stop or automatic recovery is implemented. A transport failure may indicate `command_may_have_been_sent=true`; inspect physical state before any new action.

## Audit

Kernel events record operation lifecycle; task directories hold full results and errors. See [execution records](../reference/records.md). Records and process isolation are diagnostic tools, not complete safety certification or an untrusted-code sandbox.
