# Quickstart

Start with the default mock backend. These examples do not require real hardware.

## 1. Inspect interfaces

```bash
agentic status
agentic catalog
agentic call system.info
agentic app-config pick_block
```

`status` only queries an existing Kernel and can return `kernel_unavailable` before startup. `catalog` starts the Kernel when needed; it does not certify hardware health. `app-config` starts no Kernel and imports no App code.

## 2. Configure a model and chat

Set the endpoint, model and credential using the [configuration guide](environment-variables.md), then run:

```bash
agentic
```

The initial mode is conversation. Ask which SDK methods are available. Switch with `/task` to request execution; the model summarizes the recorded outcome in natural language.

## 3. Generate a policy without running it

```bash
agentic ask "Take a photo, wait five seconds, then take another" --mode task --plan-only
```

This invokes the model, validates and saves the policy, but does not run its SDK or App calls. It does not test sensors, kinematics or hardware.

## 4. Try simulated Apps

```bash
agentic app inspect_station --args '{"station":"demo"}'
agentic app pick_block --args '{"color":"red","mode":"plan"}'
```

The second command executes the App's sensing and planning workflow. App parameter `mode="plan"` differs from CLI `--plan-only`. Mock data is synthetic; on a real ROS backend this App mode reads sensors but does not move actuators.

## Next

[Client](../client/overview.md) · [SDK](../sdk/overview.md) · [ROS integration](ros.md)
