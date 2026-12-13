<h1 align="center">Ultron · An Operating System for Embodied AI</h1>

<p align="center"><a href="README.zh-CN.md" lang="zh-CN">简体中文</a> · <strong lang="en">English</strong></p>

Ultron translates natural language requests into Python policies. For a station inspection, a policy can read robot status and capture a camera frame through the SDK. The kernel schedules each call and records its result.

[Quick start](#quick-start) · [English documentation](gitbook/en/README.md) · [SDK reference](gitbook/en/sdk/overview.md) · [App development guide](gitbook/en/agentic-app/develop-agent-apps.md)

## System architecture

[![Ultron architecture showing how the embodied compiler generates a policy and how the SDK routes requests to the Ultron kernel and the host operating system](gitbook/.gitbook/assets/ultron-architecture.png)](gitbook/.gitbook/assets/ultron-architecture.png)

The diagram shows the overall design. The table traces a station inspection through the current implementation.

| Layer | Role in a station inspection | Code and documentation |
| --- | --- | --- |
| Apps and Skills | Users can install optional extensions. | [Extension API](agentic/execution/apps.py) |
| Embodied compiler | The client uses the request, conversation context, and available capabilities to generate and validate a Python policy. The policy can call an existing app or compose individual SDK calls. | [Client](client/src) · [Policy validation](agentic/execution/policy.py) |
| Ultron SDK | The inspection policy calls `sdk.robot.status()` followed by `sdk.robot.snapshot()`. The SDK also provides access to system services, language models, and session memory. | [Typed SDK interfaces](agentic/sdk) |
| Ultron kernel | The kernel checks dependencies, permissions, and resource availability for each SDK call. If two sessions need exclusive access to the same device, one waits. | [Kernel](agentic/kernel) · [Scheduling](gitbook/en/kernel-modules/scheduler.md) |
| Operating system and hardware | Adapters route calls to the configured backend. The default mock backend returns simulated data. On Linux, the ROS backend can capture an image from a configured camera topic. | [Adapters](agentic/adapters) · [ROS setup](gitbook/en/getting-started/ros.md) |

The kernel implements queues for model inference, memory, perception, and manipulation. It reserves queues for navigation, storage, and external tools. The delivery app and the range of robots in the diagram illustrate the intended scope of the architecture. Run `agentic sdk list` to see which capabilities your backend provides. [Queue and resource design (in Chinese)](gitbook/zh/agentic-runtime/capability-design.md)

## Quick start

### Run a mock inspection

Use Python 3.10 or later and choose an empty installation directory. The Bash commands below install Ultron under `$HOME/ultron`. The installer creates a virtual environment, downloads Node.js, and builds the client. It needs access to the Python and npm package registries and to nodejs.org.

```bash
git clone https://github.com/SZXtiantian/Ultron.git
cd Ultron
python deploy/install.py --root "$HOME/ultron"
export PATH="$HOME/ultron/bin:$PATH"

agentic sdk call system.info
agentic sdk call robot.status --args '{}' --json
```

The first `agentic` command reports host information. The second runs an inspection on the mock backend without a robot or model API key. Look for `station_label` set to `demo`, `navigated` set to `false` (the robot stayed at its current station), and simulated frame metadata in `frame`. On Windows, start the CLI with `bin\agentic.cmd` in the installation directory. [Installation guide](gitbook/en/getting-started/installation.md)

### Generate a policy from a request

In the installation directory, open `config/agentic.toml` and set `base_url` and `model` under `[llm]`. Set the `AGENTIC_LLM_API_KEY` environment variable to your provider’s API key. [Model configuration](gitbook/en/getting-started/environment-variables.md)

```bash
agentic plan "Check the robot's status at the current station, labeled demo, and take a photo."
```

A policy can read status and capture a frame through the SDK.

```python
async def main(sdk, apps):
    status = await sdk.robot.status()
    photo = await sdk.robot.snapshot()
    return {"status": status, "photo": photo}
```

To execute tasks interactively, start `agentic` and enter `/mode task`. Use `agentic task list` to inspect tasks and `agentic resource list` to check which resources are in use. [Client guide](gitbook/en/client/overview.md)

## Develop apps and connect hardware

- [Write an optional App](gitbook/en/agentic-app/develop-agent-apps.md)
- **Connect a robot.** On Linux, configure the ROS environment, camera topic, and robot parameters, then check image capture and status readings. Physical motion is disabled by default. When motion is enabled, the default configuration requires operator confirmation for each action. [Example configuration](config/agentic.example.toml) · [Permissions and execution records](gitbook/en/agentic-runtime/permissions-safety-audit.md)

## License

[Apache License 2.0](LICENSE)
