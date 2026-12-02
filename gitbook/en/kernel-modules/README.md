# Kernel modules

The Kernel receives, schedules and records SDK operations. Natural-language conversation and business code generation belong to the client.

| Module | Responsibility |
| --- | --- |
| `bootstrap.py` | Select adapters and assemble services/catalog |
| `runtime.py` | Kernel composition and lifecycle |
| `server.py` | Process entry, exclusive root ownership and endpoint file |
| `gateway.py` | Loopback RPC, authentication and task/operation routing |
| `catalog.py` | Register contracts, resource requirements and handlers |
| `tasks.py` | ACBs, multi-task admission, deadlines, cancellation and persistence |
| `scheduler.py` | Dependencies, confirmation, resources, timeouts and results |
| `resources.py` | Named resource mutexes |
| `permissions.py` | Motion admission and operator decisions |
| `operations.py` | Operation records and terminal states |
| `events.py` | Append operation lifecycle facts |
| `services/` | robot/system/llm handlers and resource policy |

SDK methods do not import ROS. Calls follow protocol → gateway → scheduler → service → adapter. Services do not recursively call the public SDK.

Prototype names such as memory, world_model, tool and skill_library do not describe implemented current Kernel modules. Use this map and the current source.
