# Conversations, insertion and stopping

Each conversation stores its own context, mode and task references under var/conversations/<id>/. The default conversation can initially load legacy var/context/current.json. Switching preserves background tasks; exiting preserves history.

| Control | Action |
| --- | --- |
| /mode chat, /mode task | Select conversation/mode task mode |
| /new title | Create and select a conversation |
| /sessions, /switch ID | List/select saved conversations, accepting unique prefixes |
| /tasks, /tasks ACB_ID | Inspect tasks and records |
| /stop, Ctrl+C | Stop this conversation's planning and ACBs, waiting for cleanup |
| /stop ACB_ID | Cancel one task |
| /exit | Detach; Kernel-owned ACBs continue |
| /delete [name or ID] | Stop/delete; default is protected |
| /clear | Clear this history/display, retaining task records |
| Enter, Shift+Enter | Send/newline |
| Ctrl+T, Ctrl+O | Mode/step display |

## Insertion

Input during planning/validation supplements the request and revokes the old draft. Stale responses cannot submit. Input during execution defaults to a follow-up, planned from fresh facts after predecessor success; failure never automatically continues.

- /send parallel text: independent task, concurrent if resources allow.
- /send after text: follow-up.
- /send replace text: atomically replace a queued ACB; reject if it has started.
- /send interrupt text: stop this conversation and wait for cleanup before a new task.

YES approves only the displayed operation; NO declines. Stop is not an emergency stop. Unknown device state quarantines resources, with no automatic homing or gripper release. See [scheduling](../kernel-modules/scheduler.md).

## Context

Default history budget is 96000 characters. Configurable context_tokens=64000 and output_tokens=8192 represent a target total window and output reservation; match provider support. Estimates and UI percentages are not exact provider token usage. Older history is summarized when oversized or too numerous; mandatory knowledge/current input exceeding budget is rejected rather than silently truncating system rules.

Only compact task facts, relevant results/errors and artifact references enter history. Full records remain on disk. Compaction, restored history and completion events do not grant motion authorization.

Conversation mode submits no robot tasks. Knowledge lookup does not probe ROS; actual model requests use Kernel-owned processes/resources. Multiple conversations belong to one operating-system user; multi-tenant account isolation is not provided.

[Complete command reference and deletion rules](commands.md)
