# Command line

Global `--root PATH` selects the deployment and `--json` requests structured output. `agentic` defaults to `chat`. `--args` accepts a JSON object.

| Command | Purpose |
| --- | --- |
| `agentic init` | Initialize a root without overwriting existing configuration; does not install the full Node client |
| `agentic status` | Query a running Kernel |
| `agentic kernel start` | Start or connect to the Kernel |
| `agentic kernel stop` | Stop the Kernel; use manually only when idle |
| `agentic catalog` | Describe registered capabilities, starting the Kernel if needed |
| `agentic call <capability> --args '{}'` | Submit one SDK operation without model planning |
| `agentic app <app_id> --args '{}'` | Run a selected App without model planning |
| `agentic app-config <app_id>` | Inspect effective App settings and sources without starting the Kernel |
| `agentic ask "text" --mode chat` | One conversation turn |
| `agentic ask "text" --mode task` | One model-planned task |
| `agentic run policy.py` | Validate and run a local policy |
| `agentic chat` | Interactive TUI |
| `agentic chat --plain` | Line-input client |

`call`, `app`, `ask` and `run` support `--plan-only`; use `--mode task` for task planning via `ask`. One-shot `ask` declines operations requiring interactive approval; use the interactive client for confirmation rather than disabling the policy to bypass a prompt.

```bash
agentic --help
agentic app --help
agentic call system.sleep --args '{"seconds":1}'
agentic app-config pick_block --json
agentic run policy.py --plan-only
```

The user-facing CLI command `call robot.snapshot` is distinct from the public policy method `sdk.robot.snapshot()`. There is no public string-based `sdk.call`.

## Task management

```bash
agentic tasks --json
agentic task-status ACB_ID --json
agentic cancel ACB_ID
agentic stop-conversation CONVERSATION_ID
agentic resources --json
agentic reset-resource NAME --verified-stopped
```

Reset requires independent operator verification that the device stopped; held resources cannot be reset. TUI Ctrl+C stops the conversation; /exit detaches without stopping ACBs.
