# SDK overview

The SDK is a typed Python interface for policies and Apps. `agentic/sdk/contracts.py` defines the authoritative contracts; `deploy/generate_sdk.py` generates domain `client.py` and `types.py`. Parameter/result tables describe contract version 5. Runtime support comes from `agentic sdk list`.

## Domains

| Namespace | Purpose |
| --- | --- |
| [sdk.robot](robot-api/README.md) | Generic sensing, feedback, kinematics, arm/joint/gripper control |
| [sdk.system](system-api/README.md) | Host information and monotonic waiting |
| [sdk.llm](llm-api/README.md) | Text generation from explicit messages |
| [sdk.memory](memory-api/README.md) | Scoped explicit factual memory |

Block detection and grasp steps belong to Apps. Arbitrary file/process access and real navigation are not implemented SDK facilities. `apps.run` is an execution-layer entry, not a Kernel SDK method.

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

Multiple ACBs share the same operation scheduler. See [scheduling](../kernel-modules/scheduler.md).

## Memory SDK

Typed sdk.memory.remember(key,value,scope="session"), search(query,scope="session",limit=5), and forget(key,scope="session") enter the Memory lane. Scopes are session/user/robot; Session identity comes from the Kernel. This is a single-local-user deployment, not multi-tenant authorization. Bounded lexical/CJK matching is not semantic search. Facts carry key/value/source/updated_at; they never authorize motion or replace current feedback. Each scope holds up to 512 facts. Writes require explicit user intent; chat is not automatically stored as memory. See the installed Memory Skill and runtime schemas.
