<p align="center"><a href="gitbook/.gitbook/assets/ultron-transparent-hd.png"><img src="gitbook/.gitbook/assets/ultron-robot.png" alt="Ultron robot" width="128" height="128"></a></p>

<h1 align="center">Ultron · An Operating System for Embodied AI</h1>

<p align="center"><a href="README.zh-CN.md" lang="zh-CN">简体中文</a> · <strong lang="en">English</strong></p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="gitbook/en/README.md">English documentation</a> ·
  <a href="gitbook/en/sdk/overview.md">SDK reference</a> ·
  <a href="gitbook/en/agentic-app/develop-agent-apps.md">App development guide</a>
</p>

<p align="center">
  <a href="gitbook/en/getting-started/installation.md"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&amp;logoColor=white"></a>
  <a href="gitbook/en/getting-started/ros.md"><img alt="ROS 2" src="https://img.shields.io/badge/ROS-2-22314E?logo=ros&amp;logoColor=white"></a>
  <a href="LICENSE"><img alt="Apache License 2.0" src="https://img.shields.io/badge/License-Apache%202.0-4E7D32"></a>
  <a href="https://github.com/SZXtiantian/Ultron/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/SZXtiantian/Ultron?style=flat&amp;logo=github"></a>
</p>

Ultron is an operating system for embodied AI. Its guiding idea is that developers can build applications around human intent, with robots of different forms carrying out the same task in ways that suit how they sense and act. Our aim is to turn goals expressed in natural language into action in the physical world, across devices and environments.

<a name="system-architecture"></a>

## 🧩 System architecture

[![Ultron architecture showing how the embodied compiler generates a policy and how the SDK routes requests to the Ultron kernel and the host operating system](gitbook/.gitbook/assets/ultron-architecture.png)](gitbook/.gitbook/assets/ultron-architecture.png)

The diagram shows the overall design. The table traces a station inspection through the current implementation.

| Layer | Role in a station inspection | Code and documentation |
| --- | --- | --- |
| App and Skill libraries | The `inspect_station` app implements the inspection. Its companion Skill tells the planner which arguments the app accepts and what it returns. | [Inspection app](apps/inspect_station/main.py) · [Inspection Skill](skills/app/inspect_station/SKILL.md) |
| Embodied compiler | The client uses the request, conversation context, and available capabilities to generate and validate a Python policy. The policy can call an existing app or compose individual SDK calls. | [Client](client/src) · [Policy validation](agentic/execution/policy.py) |
| Ultron SDK | The inspection app calls `sdk.robot.status()` followed by `sdk.robot.snapshot()`. The SDK also provides access to system services, language models, and session memory. | [Typed SDK interfaces](agentic/sdk) |
| Ultron kernel | The kernel checks dependencies, permissions, and resource availability for each SDK call. If two sessions need exclusive access to the same device, one waits. | [Kernel](agentic/kernel) · [Scheduling](gitbook/en/kernel-modules/scheduler.md) |
| Operating system and hardware | Adapters route calls to the configured backend. The default mock backend returns simulated data. On Linux, the ROS backend can capture an image from a configured camera topic. | [Adapters](agentic/adapters) · [ROS setup](gitbook/en/getting-started/ros.md) |

The kernel implements queues for model inference, memory, perception, and manipulation. It reserves queues for navigation, storage, and external tools. The delivery app and the range of robots in the diagram illustrate the intended scope of the architecture. Run `agentic sdk list` to see which capabilities your backend provides. [Queue and resource design (in Chinese)](gitbook/zh/agentic-runtime/capability-design.md)

<a name="quick-start"></a>

## 🚀 Quick start

### Run a mock inspection

Use Python 3.10 or later and choose an empty installation directory. The Bash commands below install Ultron under `$HOME/ultron`. The installer creates a virtual environment, downloads Node.js, and builds the client. It needs access to the Python and npm package registries and to nodejs.org.

```bash
git clone https://github.com/SZXtiantian/Ultron.git
cd Ultron
python deploy/install.py --root "$HOME/ultron"
export PATH="$HOME/ultron/bin:$PATH"

agentic sdk call system.info
agentic app run inspect_station --args '{"station":"demo"}' --json
```

The first `agentic` command reports host information. The second runs an inspection on the mock backend without a robot or model API key. Look for `station_label` set to `demo`, `navigated` set to `false` (the robot stayed at its current station), and simulated frame metadata in `frame`. On Windows, start the CLI with `bin\agentic.cmd` in the installation directory. [Installation guide](gitbook/en/getting-started/installation.md)

### Generate a policy from a request

In the installation directory, open `config/agentic.toml` and set `base_url` and `model` under `[llm]`. Set the `AGENTIC_LLM_API_KEY` environment variable to your provider’s API key. [Model configuration](gitbook/en/getting-started/environment-variables.md)

```bash
agentic plan "Check the robot's status at the current station, labeled demo, and take a photo."
```

`agentic plan` generates, validates, and saves a script for review. A policy that reuses the inspection app can be a single app call.

```python
async def main(sdk, apps):
    return await apps.run("inspect_station", station="demo")
```

To execute tasks interactively, start `agentic` and enter `/mode task`. Use `agentic task list` to inspect tasks and `agentic resource list` to check which resources are in use. [Client guide](gitbook/en/client/overview.md)

<a name="develop-apps-and-connect-hardware"></a>

## 🛠️ Develop apps and connect hardware

- **Write an app.** Put task logic in a Python function that calls the SDK, declare parameters and configuration in `app.toml`, and write a Skill that helps the planner use the app. The `pick_block` example combines RGB images, point clouds, and arm motion planning to locate a block of a specified color and plan a grasp. [App development guide](gitbook/en/agentic-app/develop-agent-apps.md) · [Block grasping example](gitbook/en/agentic-app/pick-block.md)
- **Connect a robot.** On Linux, configure the ROS environment, camera topic, and robot parameters, then check image capture and status readings. Physical motion is disabled by default. When motion is enabled, the default configuration requires operator confirmation for each action. [Example configuration](config/agentic.example.toml) · [Permissions and execution records](gitbook/en/agentic-runtime/permissions-safety-audit.md)

<a name="license"></a>

## 📄 License

[Apache License 2.0](LICENSE)
