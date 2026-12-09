# Welcome to Agentic OS

Agentic OS connects a natural-language client, a composable robot SDK and a kernel that schedules individual SDK calls. Users can discuss a task or have the client generate a complete Python policy that uses SDK methods and executable Apps.

This documentation describes `0.3.1.dev1`, SDK contract version `4`. The prototype's `AgentContext`, `ctx.*` interfaces and separate bridge workspace are no longer the current architecture.

## Start here

| Goal | Documentation |
| --- | --- |
| Install with a simulated robot | [Installation](getting-started/installation.md), [Quickstart](getting-started/quickstart.md) |
| Use the terminal client | [Conversation and context](client/overview.md), [Commands](client/commands.md) |
| Understand execution | [Architecture](agentic-runtime/architecture.md), [Task pipeline](agentic-runtime/overview.md) |
| Build an App | [Development](agentic-app/develop-agent-apps.md), [Manifest](agentic-app/app-manifest.md) |
| Read the interface reference | [SDK overview](sdk/overview.md) |
| Connect real hardware | [ROS integration](getting-started/ros.md) |

## Current scope

The public domains are `sdk.robot`, `sdk.system` and `sdk.llm`. Robot methods expose images, point clouds, transforms, feedback, kinematics, arm plans, joint targets and gripper control. Object selection and grasp workflows belong to Apps.

`inspect_station` reads status and captures a frame at the current location; it does not navigate. `pick_block` localizes by color and performs open, approach, descend and close; it does not lift, place or independently verify a successful grasp.

The default backend is simulated and motion is disabled. Real ROS operation requires explicit environment configuration, compatible vendor interfaces and calibration. Simulation, planning and command completion provide different kinds of evidence.

## Documentation index

### Getting Started

- [Installation](getting-started/installation.md)
- [Quickstart](getting-started/quickstart.md)
- [Configuration](getting-started/environment-variables.md)
- [ROS integration](getting-started/ros.md)

### Client

- [Conversation and context](client/overview.md)
- [Commands](client/commands.md)

### Agentic Runtime

- [Task pipeline](agentic-runtime/overview.md)
- [Architecture](agentic-runtime/architecture.md)
- [Permissions and audit](agentic-runtime/permissions-safety-audit.md)

### Agent App

- [Using Apps](agentic-app/overview.md)
- [Developing Apps](agentic-app/develop-agent-apps.md)
- [App manifest and configuration](agentic-app/app-manifest.md)
- [Color block picking](agentic-app/pick-block.md)
- [Testing Apps](agentic-app/testing.md)

### SDK

- [SDK overview](sdk/overview.md)
- [Robot SDK](sdk/robot-api/README.md)
- [System SDK](sdk/system-api/README.md)
- [Llm SDK](sdk/llm-api/README.md)

### Kernel Modules

- [Kernel modules](kernel-modules/README.md)
- [Scheduling and resources](kernel-modules/scheduler.md)

### Reference

- [SDK and App Skills](reference/skills.md)
- [Execution records](reference/records.md)
- [Error model](reference/errors.md)
- [Layouts](reference/layout.md)

### Community

- [Contributing](community/contribute.md)
