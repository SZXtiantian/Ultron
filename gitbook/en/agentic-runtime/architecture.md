# Architecture and boundaries

```mermaid
flowchart TD
    User --> Client[Client: conversation, context, LLM planning]
    Skills[SDK / App Skills] --> Client
    Client --> Policy[Complete Python policy]
    Policy --> Apps[Executable Apps]
    Policy --> SDK[Typed SDK]
    Apps --> SDK
    SDK --> Gateway[Authenticated local protocol]
    Gateway --> Kernel[Tasks, scheduling, resources, permissions, records]
    Kernel --> Services[Domain services]
    Services --> Adapters[ROS / mock / model adapters]
    Adapters --> Hardware[ROS stack and devices]
```

## Responsibilities

| Layer | Responsibility | Source |
| --- | --- | --- |
| Client | Conversation, context, modes, model planning and summaries, progress UI | `client/src/` |
| Execution | Policy validation, child workers, App loading, private client pipe | `agentic/execution/` |
| SDK | Typed methods, requests/results, operation handles and contracts | `agentic/sdk/` |
| Protocol | Internal JSON codec and authenticated loopback RPC | `agentic/protocol/` |
| Kernel | Registration, multiple ACBs, operation scheduling, permissions and events | `agentic/kernel/` |
| Services | Dispatch scheduled operations to adapters without SDK recursion | `agentic/kernel/services/` |
| Adapters | ROS, synthetic robot and model-provider integration | `agentic/adapters/` |
| Apps | Executable business workflows using the SDK; no nested Apps | `apps/` |
| Skills | Model-facing knowledge; no executable or nested Skills | `skills/sdk/`, `skills/app/` |

## Model responsibility

The client model interprets requests, chooses Apps or composes Apps and SDK calls, and writes a complete policy. It later explains execution records. It does not provide real-time control, physical feedback or its own motion approval. `sdk.llm.chat` is a text and image understanding capability available to tasks and Apps.

## Hardware boundary

Apps access hardware through the SDK and Kernel. ROS imports and vendor messages stay in ROS adapters. Package-local adapters replace the prototype's separate `ros2_bridge_src` workspace. Agentic does not own vendor ROS startup and does not implement complete real-time or collision-aware motion planning.

Generated policies use a restricted Python subset; installed Apps are trusted code. Child-process isolation is not a production security sandbox for untrusted Apps.
