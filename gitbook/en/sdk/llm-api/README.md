# LLM SDK

Domain methods pass through Kernel contracts, permissions, scheduling and recording. Availability comes from `agentic sdk list`; not every SDK method is registered by every backend.

| Method | Purpose | Effect |
| --- | --- | --- |
| [sdk.llm.chat](chat.md) | Generate text with the configured model; no implicit file or image access | `model` |

[Common calls and scheduling](../overview.md)
