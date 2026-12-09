# CLI and interactive commands

## Open the client

```bash
agentic
agentic chat --session "workbench" --mode task
agentic chat --plain
```

agentic defaults to chat. --root selects the deployment; --json requests structured output. --session selects an existing name, full ID or unique prefix and never creates one. --mode chat/task selects the initial mode.

## One-shot requests

```bash
agentic ask "Describe available capabilities"
agentic ask "Perform an explicit task" --mode task
agentic plan "Take a photo, wait five seconds and take another"
```

ask defaults to discussion; task mode can execute. plan generates, validates and saves a script without running its SDK/App calls. One-shot ask declines interactive motion approval; use the interactive client when approval is needed.

## Administration and development

| Group | Commands | Purpose |
| --- | --- | --- |
| Health | status | Query an existing Kernel |
| Kernel | kernel start / stop | Start or stop an idle Kernel |
| Sessions | session list / new [name] | List/create |
| Sessions | session delete / stop selector | Stop then delete, or stop only; default is protected |
| Tasks | task list [--session selector] | List tasks |
| Tasks | task show / stop ID | Inspect/cancel using a full ID or unique prefix |
| Resources | resource list | Leases, waiting and quarantine |
| Resources | resource reset name --verified-stopped | Operator-verified isolation reset |
| SDK | sdk list / call name --args '{}' | Catalog/direct call, without model planning |
| Apps | app list / run name --args '{}' | Catalog/direct executable App |
| Apps | app config name | Effective settings without App import or Kernel startup |
| Scripts | run file.py [--plan-only] | Validate/run a local policy |
| Setup | init | Initialize a root, not a full installation |

sdk call, app run and run support --plan-only, which prepares a script only. App parameter mode="plan" runs the App and can read real sensors.

## Shared TUI and line-input commands

| Command | Action |
| --- | --- |
| /help | Help |
| /mode [chat or task] | Inspect/select mode |
| /new [name] | Create/select; omitted names are automatically unique |
| /sessions | Short IDs, names and current marker; no numbered indexes |
| /switch name or ID | Resolve an existing session; missing/ambiguous input fails |
| /delete [name or ID] | Stop/delete, defaulting to current; return to default after deleting current |
| /tasks [ID] | Current-session list/details |
| /stop [ID] | Stop all work in this session, or cancel one task |
| /send parallel or after or replace or interrupt text | Explicit insertion relationship |
| /clear | Clear this history, keeping records/artifacts |
| /exit | Detach; background tasks continue |

Ordinary input supplements a draft during planning or follows an executing task. parallel is independent; after follows; replace accepts only a draft or queued ACB; interrupt waits for stopping before processing a new task.

Enter sends, Shift+Enter inserts a newline, Ctrl+T changes mode, Ctrl+O expands steps and Ctrl+C stops the session. YES/NO respond to the displayed approval only. Stop is not emergency stop; uncertain hardware resources are quarantined.

## Deletion boundary

Deletion removes only session metadata, mode and context, retaining tasks, photos and installation configuration. default cannot be deleted; clear its context instead. Stale clients cannot recreate deleted directories. Selectors resolve by full ID, unique name, then unique ID prefix; ambiguity requires a full ID.
