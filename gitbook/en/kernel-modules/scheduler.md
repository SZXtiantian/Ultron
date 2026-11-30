# Scheduling, resources and operation states

## Scheduling unit

Each SDK call is one Operation. An App or entire policy is not the smallest unit. One user task can contain multiple operations even though only one user task is active.

A direct await waits before continuing. `sdk.submit` allows several Calls to be submitted before `sdk.wait`; dependencies and declared resources determine concurrency.

## Resource policy

Locks are explicitly declared by services, not inferred by an optimizing scheduler. Most real sensing, feedback, planning and motion calls conservatively share arm/gripper/camera/base resources. Separate arm and gripper interfaces therefore do not imply simultaneous motion. status/model avoid these device locks, system.sleep uses no device resource, and model calls use the llm resource.

## States

```text
queued → [awaiting_approval] → running → succeeded
                                  ├── failed
                                  ├── timed_out
                                  └── cancelled
unsuccessful predecessor → blocked
```

Dependency/resource waiting counts toward operation execution timeout. Approval has a separate 120-second limit and is also bounded by the task deadline. Operations do not automatically retry. Task closure cancels unfinished operations and persists records.

One failure does not retract independent operations already running. Design dependencies around shared physical state. Priority preemption, real-time guarantees, concurrent users and hardware emergency stop are not implemented.
