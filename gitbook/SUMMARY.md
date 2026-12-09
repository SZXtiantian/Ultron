# Table of contents

* [Agentic OS](README.md)
* [欢迎](zh/README.md)
* [English documentation](en/README.md)

## Getting Started

* [安装](zh/getting-started/installation.md)
* [快速开始](zh/getting-started/quickstart.md)
* [配置与环境变量](zh/getting-started/environment-variables.md)
* [ROS 接入](zh/getting-started/ros.md)

## Client

* [对话、任务与上下文](zh/client/overview.md)
* [命令行](zh/client/commands.md)
* [上下文与长期记忆](zh/client/context.md)

## Agentic Runtime

* [任务执行流程](zh/agentic-runtime/overview.md)
* [整体架构与边界](zh/agentic-runtime/architecture.md)
* [SDK、队列与资源统一设计](zh/agentic-runtime/capability-design.md)
* [权限、执行边界与审计](zh/agentic-runtime/permissions-safety-audit.md)

## Agent App

* [如何使用 App](zh/agentic-app/overview.md)
* [开发 App](zh/agentic-app/develop-agent-apps.md)
* [App Manifest 与配置](zh/agentic-app/app-manifest.md)
* [按颜色抓取木块](zh/agentic-app/pick-block.md)
* [测试 App](zh/agentic-app/testing.md)

## SDK

* [SDK 概览](zh/sdk/overview.md)
* [Robot SDK](zh/sdk/robot-api/README.md)
  * [sdk.robot.status](zh/sdk/robot-api/status.md)
  * [sdk.robot.snapshot](zh/sdk/robot-api/snapshot.md)
  * [sdk.robot.move](zh/sdk/robot-api/move.md)
  * [sdk.robot.plan_relative_move](zh/sdk/robot-api/plan_relative_move.md)
  * [sdk.robot.execute_arm_plan](zh/sdk/robot-api/execute_arm_plan.md)
  * [sdk.robot.model](zh/sdk/robot-api/model.md)
  * [sdk.robot.get_joint_state](zh/sdk/robot-api/get_joint_state.md)
  * [sdk.robot.set_joint_pulses](zh/sdk/robot-api/set_joint_pulses.md)
  * [sdk.robot.offset_joint_pulses](zh/sdk/robot-api/offset_joint_pulses.md)
  * [sdk.robot.gripper_state](zh/sdk/robot-api/gripper_state.md)
  * [sdk.robot.set_gripper](zh/sdk/robot-api/set_gripper.md)
  * [sdk.robot.arm_pose](zh/sdk/robot-api/arm_pose.md)
  * [sdk.robot.forward_kinematics](zh/sdk/robot-api/forward_kinematics.md)
  * [sdk.robot.inverse_kinematics](zh/sdk/robot-api/inverse_kinematics.md)
  * [sdk.robot.plan_arm_move](zh/sdk/robot-api/plan_arm_move.md)
  * [sdk.robot.point_cloud](zh/sdk/robot-api/point_cloud.md)
  * [sdk.robot.transform_points](zh/sdk/robot-api/transform_points.md)
* [System SDK](zh/sdk/system-api/README.md)
  * [sdk.system.info](zh/sdk/system-api/info.md)
  * [sdk.system.sleep](zh/sdk/system-api/sleep.md)
* [Memory SDK](zh/sdk/memory-api/README.md)
* [Llm SDK](zh/sdk/llm-api/README.md)
  * [sdk.llm.chat](zh/sdk/llm-api/chat.md)

## Kernel Modules

* [Kernel 模块](zh/kernel-modules/README.md)
* [调度、资源与操作状态](zh/kernel-modules/scheduler.md)
* [Robot SDK 资源策略](zh/kernel-modules/robot-resources.md)

## Reference

* [SDK Skill 与 App Skill](zh/reference/skills.md)
* [执行记录与产物](zh/reference/records.md)
* [错误模型](zh/reference/errors.md)
* [仓库与部署目录](zh/reference/layout.md)

## Community

* [如何贡献](zh/community/contribute.md)
