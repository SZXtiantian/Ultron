# SDK overview

The SDK is a typed Python interface for policies and Apps. `agentic/sdk/contracts.py` defines the authoritative contracts; `deploy/generate_sdk.py` generates domain `client.py` and `types.py`. Parameter/result tables describe contract version 4. Runtime support comes from `agentic catalog`.

## Domains

| Namespace | Purpose |
| --- | --- |
| [sdk.robot](robot-api/README.md) | Generic sensing, feedback, kinematics, arm/joint/gripper control |
| [sdk.system](system-api/README.md) | Host information and monotonic waiting |
| [sdk.llm](llm-api/README.md) | Text generation from explicit messages |

Block detection and grasp steps belong to Apps. Arbitrary file/process access, long-term memory and real navigation are not implemented SDK facilities. `apps.run` is an execution-layer entry, not a Kernel SDK method.

## Calls and results

```python
async def main(sdk, apps):
    photo = await sdk.robot.snapshot()
    return photo
```

Domain methods create typed Calls; awaiting submits and waits for a typed result. Read attributes such as `photo.image_path` and `plan.id`; optional attributes may be None. App dictionaries and dictionary-valued result fields use indexing. The execution layer converts final results to JSON.

Failures raise `AgenticError`, not a universal `ok/result` wrapper. Task/operation record fields are distinct from SDK success results.

## Submission and dependencies

```python
async def main(sdk, apps):
    host = await sdk.submit(sdk.system.info())
    photo = await sdk.submit(sdk.robot.snapshot())
    return {"host": await sdk.wait(host), "photo": await sdk.wait(photo)}
```

| Method | Input | Result |
| --- | --- | --- |
| `await sdk.catalog()` | None | Current capability descriptions |
| `await sdk.submit(call, after=[], timeout=None)` | Typed Call, predecessor handles and optional timeout in seconds | `Operation[T]` handle |
| `await sdk.wait(handle)` | Handle submitted by the same SDK | Result `T`, or an exception |

A Call may be submitted once. Use `after=[previous]` for dependencies; a failed predecessor blocks dependent execution. Resource conflicts still serialize; independent submitted calls may run concurrently. There is no public string-based `sdk.call` or `sdk.submit("robot.snapshot")`.

One active user task does not mean all SDK operations are serial. See [scheduling](../kernel-modules/scheduler.md).
