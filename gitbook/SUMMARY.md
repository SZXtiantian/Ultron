# Table of contents

* [README](README.md)
* [欢迎](zh/README.md)

## Getting Started

* [安装](zh/getting-started/installation.md)
* [快速开始](zh/getting-started/quickstart.md)
* [环境变量配置](zh/getting-started/environment-variables.md)

## Agentic Runtime

* [Runtime 概览](zh/agentic-runtime/overview.md)
* [架构边界](zh/agentic-runtime/architecture.md)
* [权限、安全与审计](zh/agentic-runtime/permissions-safety-audit.md)
* [Runtime 错误模型](zh/agentic-runtime/errors.md)

## Agent App

* [如何使用 Agent App](zh/agentic-app/overview.md)
* [如何开发 Agent App](zh/agentic-app/develop-agent-apps.md)
* [App Manifest](zh/agentic-app/app-manifest.md)
* [测试 Agent App](zh/agentic-app/testing.md)

## Agent App SDK

* [SDK 概览](zh/sdk/overview.md)
* [Robot API](zh/sdk/robot-api/README.md)
  * [ctx.robot.get\_state](zh/sdk/robot-api/get_state.md)
  * [ctx.robot.navigate\_to](zh/sdk/robot-api/navigate_to.md)
  * [ctx.robot.inspect\_area](zh/sdk/robot-api/inspect_area.md)
  * [ctx.robot.stop](zh/sdk/robot-api/stop.md)
* [World API](zh/sdk/world-api/README.md)
  * [ctx.world.resolve\_place](zh/sdk/world-api/resolve_place.md)
* [Memory API](zh/sdk/memory-api/README.md)
  * [ctx.memory.remember](zh/sdk/memory-api/remember.md)
  * [ctx.memory.recall](zh/sdk/memory-api/recall.md)
* [Human API](zh/sdk/human-api/README.md)
  * [ctx.human.ask](zh/sdk/human-api/ask.md)
* [Report API](zh/sdk/report-api/README.md)
  * [ctx.report.say](zh/sdk/report-api/say.md)
  * [ctx.report.log](zh/sdk/report-api/log.md)
* [LLM API](zh/sdk/llm-api/README.md)
  * [ctx.llm.chat\_json](zh/sdk/llm-api/chat_json.md)
* [Perception API](zh/sdk/perception-api/README.md)
  * [ctx.perception.observe](zh/sdk/perception-api/observe.md)
  * [ctx.perception.capture\_photo](zh/sdk/perception-api/capture_photo.md)
* [Arm API](zh/sdk/arm-api/README.md)
  * [ctx.arm.get\_state](zh/sdk/arm-api/get_state.md)
  * [ctx.arm.move\_named](zh/sdk/arm-api/move_named.md)
* [Gripper API](zh/sdk/gripper-api/README.md)
  * [ctx.gripper.open](zh/sdk/gripper-api/open.md)
  * [ctx.gripper.close](zh/sdk/gripper-api/close.md)
  * [ctx.gripper.set](zh/sdk/gripper-api/set.md)
* [Storage API](zh/sdk/storage-api/README.md)
  * [ctx.storage.list\_recent\_photos](zh/sdk/storage-api/list_recent_photos.md)
* [Agentic System Calls](zh/sdk/kernel-api/README.md)
  * [context](zh/sdk/kernel-api/context.md)
  * [memory](zh/sdk/kernel-api/memory.md)
  * [storage](zh/sdk/kernel-api/storage.md)
  * [tool](zh/sdk/kernel-api/tool.md)
  * [skill](zh/sdk/kernel-api/skill.md)
  * [llm](zh/sdk/kernel-api/llm.md)
  * [access](zh/sdk/kernel-api/access.md)

## Kernel Modules

* [Kernel Modules 概览](zh/kernel-modules/README.md)
  * [access](zh/kernel-modules/access.md)
  * [agent](zh/kernel-modules/agent.md)
  * [capability](zh/kernel-modules/capability.md)
  * [context](zh/kernel-modules/context.md)
  * [device\_arbitration](zh/kernel-modules/device_arbitration.md)
  * [hooks](zh/kernel-modules/hooks.md)
  * [human](zh/kernel-modules/human.md)
  * [llm\_core](zh/kernel-modules/llm_core.md)
  * [memory](zh/kernel-modules/memory.md)
  * [model\_library](zh/kernel-modules/model_library.md)
  * [perception](zh/kernel-modules/perception.md)
  * [scheduler](zh/kernel-modules/scheduler.md)
  * [skill\_library](zh/kernel-modules/skill_library.md)
  * [storage](zh/kernel-modules/storage.md)
  * [system\_call](zh/kernel-modules/system_call.md)
  * [tool](zh/kernel-modules/tool.md)
  * [world\_model](zh/kernel-modules/world_model.md)

## Reference

* [Skills: system 和 app](zh/reference/skills.md)
* [System Skills](zh/reference/system-skills.md)
* [错误码](zh/reference/errors.md)

## Community

* [如何贡献](zh/community/contribute.md)
