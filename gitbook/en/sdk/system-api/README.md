# System SDK

Domain methods pass through Kernel contracts, permissions, scheduling and recording. Availability comes from `agentic sdk list`; not every SDK method is registered by every backend.

| Method | Purpose | Effect |
| --- | --- | --- |
| [sdk.system.info](info.md) | Read Kernel host OS, architecture and Python version | `read` |
| [sdk.system.sleep](sleep.md) | Wait using a monotonic clock; not hard real-time | `wait` |

[Common calls and scheduling](../overview.md)
