# Conversation, tasks and context

## Modes

| Mode | Model knowledge | Behavior |
| --- | --- | --- |
| `/chat` | History, Skills, App metadata and running-Kernel or configured-backend interface metadata | Discuss only; no task device calls |
| `/task` | History, current Kernel catalog, App metadata and Skills | Clarify or generate and execute a complete policy |

Conversation knowledge does not start a Kernel or probe ROS. Configured capability metadata is not hardware health evidence. Switching modes, history and summaries do not grant new motion authorization.

## TUI controls

| Control | Action |
| --- | --- |
| Enter | Send |
| Shift+Enter | Insert a newline, subject to terminal key support |
| Ctrl+T | Toggle conversation/task mode |
| Ctrl+O | Expand/collapse steps |
| `/chat`, `/task` | Select a mode |
| `/clear` | Clear current history and summary, not just the display |
| `/help` | Show help |
| `/exit` | Exit |

`agentic chat --plain` uses line input for terminal compatibility. The TUI uses Pi terminal components; Agentic implements its own conversation and task pipeline rather than running the Pi Agent.

## Context

One context is saved at `var/context/current.json` and restored on reopening. `client.context_chars` is a history character budget, not an exact model token count. The UI percentage does not measure the provider's context-window usage.

When history exceeds the budget, the model summarizes older messages at the start of a later turn and retains recent messages. Compaction only updates text; it never resumes or retries a task. `/clear` does not delete task records or artifacts.

Multiple sessions, concurrent user tasks and an in-flight hardware emergency-stop interface are not implemented. A timeout or cancellation cannot necessarily retract an already sent command; see [execution boundaries](../agentic-runtime/permissions-safety-audit.md).
