# 从第一性原理开发 Agentic App

以 `agentic_apps/color_block_grasper_agent` 为例，写给零基础本科生。

本文假设你刚开始接触机器人，甚至还不知道 ROS2 是什么。读完以后，你应该能回答三个问题：

1. 为什么 Agentic App 不是一个普通 ROS2 程序？
2. `color_block_grasper_agent` 是怎样把“把红色颜色块夹起来”变成安全、可审计的机器人任务的？
3. 如果你要开发自己的 Agentic App，应该从哪些文件开始写，写什么，不能写什么，怎么测试？

本文对应仓库路径：

```text
/home/ubuntu/Agentic_OS_ROS_publish
  agentic_apps/color_block_grasper_agent/
```

## 0. 一句话先讲清楚

`color_block_grasper_agent` 不是直接控制机械臂的 ROS2 节点。它是一个运行在 Agentic Runtime 上面的 Agentic App。

它做的事情是：

```text
听懂用户任务
  -> 生成受约束的 JSON 计划
  -> 校验权限、安全策略和人工确认
  -> 请求 Runtime 调用“检测颜色块”“抓取颜色块”“验证是否夹住”等高层能力
  -> 记录审计、证据、结果
  -> 向用户报告成功或结构化失败原因
```

它不做的事情是：

```text
不 import rclpy
不发布 /cmd_vel
不订阅 /scan、/odom、/tf
不直接调用 Nav2 或 MoveIt
不直接写舵机控制循环
不直接读 OpenAI API key
不在真实机器人依赖缺失时假装成功
```

这就是 Agentic App 和传统机器人程序的根本区别。

## 1. 从第一性原理开始：软件为什么不能随便控制机器人？

写普通网页程序时，按钮点错了，大不了刷新页面。写机器人程序时，代码可能让真实机器移动、碰撞、夹住物体、挡住人、损坏设备。

所以第一性原理不是“怎么让代码跑起来”，而是：

> 当软件能影响真实世界时，谁有权发出动作？谁负责安全？谁负责记录？谁负责在失败时停下来？

由这个问题推出三条基本原则。

第一，任务级智能和实时控制要分开。

LLM、Agent、业务逻辑适合回答“用户想要什么”“下一步应该请求哪个能力”。它们不适合毫秒级控制电机、底盘速度或机械臂关节。实时控制应该留给 ROS2 controller、Nav2、MoveIt、厂商驱动和 AgenticOS bridge。

第二，危险动作必须经过 Runtime。

抓取、放置、导航、停止都不能由 App 直接碰硬件。App 只能通过 Agentic Runtime 请求高层能力。Runtime 再做权限检查、资源锁、安全 guard、审计日志和真实 bridge 调用。

第三，失败必须是可解释的结构化结果。

真实相机没启动、机械臂后端没配置、LLM provider 不可用、用户没确认，都不能假装成功。App 应该返回稳定错误码，例如：

```text
LLMCHAT_UNAVAILABLE
COLOR_BLOCK_CAPABILITY_UNAVAILABLE
MANIPULATION_BACKEND_UNAVAILABLE
COLOR_BLOCK_PICK_VERIFICATION_FAILED
UNVERIFIED_REAL_DEPENDENCY
```

## 2. 零基础补课：ROS2 是什么？

ROS2 可以先理解成“机器人软件之间通信的一套系统”。机器人通常有很多程序同时运行：

```text
相机程序
深度相机程序
底盘控制程序
机械臂控制程序
导航程序
感知程序
任务程序
```

这些程序要互相传数据。ROS2 提供几种常见通信方式：

| ROS2 概念 | 新手理解 | 例子 |
| --- | --- | --- |
| node | 一个正在运行的机器人程序 | 相机 node、导航 node、机械臂 node |
| topic | 持续广播的数据流 | 相机图像、雷达、里程计 |
| service | 一问一答的请求 | “给我拍一张照片” |
| action | 长时间任务，有反馈和结果 | “导航到厨房”“机械臂执行抓取” |
| message | topic/service/action 中传输的数据格式 | 图像、速度、位姿 |

传统 ROS2 应用可能会直接写：

```text
订阅相机 topic
处理图像
调用机械臂 action
发布夹爪命令
```

但 Agentic OS 的架构不允许 Agent App 这样做。

原因很简单：如果每个 App 都能直接订阅传感器、发布速度、调用机械臂，那么权限、安全、资源互斥、审计就会被绕过。

所以在这个项目里，ROS2 只应该出现在 AgenticOS-owned bridge 层。Agent App 只看到更高层、更安全的能力。

## 3. Agentic OS 的层次结构

本项目的期望层次是：

```text
User
  -> Agent App
  -> Agentic SDK
  -> Agentic Runtime / Kernel
  -> Robot Capability Layer
  -> AgenticOS Hardware Adapter / ROS2 Bridge
  -> ROS2
  -> Robot Hardware
```

逐层解释：

| 层 | 负责什么 | `color_block_grasper_agent` 中的体现 |
| --- | --- | --- |
| User | 用自然语言提出任务 | “把红色颜色块夹到左边托盘” |
| Agent App | 任务编排、计划校验、结果整理 | `agentic_apps/color_block_grasper_agent/main.py` |
| Agentic SDK | 给 App 提供上下文对象 | `AgentContext`、`ctx.llm`、`ctx.kernel.skill` |
| Runtime / Kernel | 权限、资源锁、审计、skill 执行 | `ctx.kernel.skill.call(...)` |
| Capability Layer | 统一能力接口 | `perception.detect_color_block` 等 system skill |
| ROS2 Bridge | 把能力转成 ROS2 service/action | `/agentic/perception/detect_color_block` |
| ROS2 | 机器人中间件 | node、topic、service、action |
| Hardware | 相机、机械臂、夹爪、底盘 | 真实设备 |

开发 Agentic App 时，你主要写前两层：App 目录里的 manifest、入口代码、prompt、workflow、测试。你不应该去改 ROS2、Nav2、MoveIt 或厂商驱动。

## 4. 示例 App 的目录结构

目标目录：

```text
agentic_apps/color_block_grasper_agent/
  README.md
  app.yaml
  config.json
  main.py
  prompts/system.md
  skills/find_best_block/SKILL.md
  skills/find_best_block/impl.py
  storage/.gitkeep
  tests/
  workflows/default.yaml
```

每个文件的作用：

| 文件 | 作用 |
| --- | --- |
| `README.md` | 给开发者看的说明、检查命令、真实依赖说明 |
| `app.yaml` | App 身份、入口、权限、能力依赖、安全策略、运行限制 |
| `config.json` | 分发/意图匹配等元信息 |
| `main.py` | App 的真正入口，定义 `async def run(ctx, **kwargs)` |
| `prompts/system.md` | 给 LLM 的系统提示说明 |
| `skills/find_best_block/` | App 私有 skill 示例，只做候选排序，不动机器人 |
| `storage/` | App 自己的持久化输出目录占位 |
| `tests/` | 单元测试、边界测试、依赖缺失测试 |
| `workflows/default.yaml` | 默认工作流步骤清单 |

最重要的是 `app.yaml` 和 `main.py`。如果把 Agentic App 比作一个手机应用：

```text
app.yaml  像权限申请表
main.py   像应用启动后真正执行的逻辑
tests/    像安全检查和验收标准
```

## 5. 开发总流程

开发一个 Agentic App，不是先写 Python 函数，而是按下面顺序：

```text
1. 写清楚用户任务和风险
2. 从 app_template 创建 App
3. 在 app.yaml 声明权限、能力和安全策略
4. 如果需要自然语言，定义 LLM JSON plan contract
5. 在 main.py 写确定性状态机
6. 所有机器人能力都通过 Runtime skill 调用
7. 每个危险动作后做验证
8. 写 memory/storage/report 结果
9. 写测试：manifest、边界、失败路径、smoke
10. 跑检查命令
```

下面用 `color_block_grasper_agent` 逐步展开。

## 6. 第一步：把自然语言任务变成明确需求

用户可能说：

```text
把红色颜色块夹到左边托盘。
```

本科生一开始容易想成：

```text
找红色像素
算坐标
动机械臂
打开夹爪
放下
```

但 Agentic App 要先问更高层的问题：

| 问题 | 对本例的答案 |
| --- | --- |
| 任务目标是什么？ | 抓取指定颜色块，并放到指定位置或保持夹住 |
| 会不会影响真实世界？ | 会，机械臂和夹爪会运动 |
| 需要哪些能力？ | LLM planning、机器人状态、相机、颜色检测、对中、抓取、验证、放置、人工确认、报告 |
| 谁能碰 ROS2？ | 只有 Runtime 管理的 bridge，不是 App |
| 什么时候算成功？ | 不仅运动完成，还要视觉验证确实夹住目标颜色块 |
| 失败怎么表达？ | 返回稳定 `error_code`、`reason`、`missing`、`next_action` |

所以这个 App 的核心需求不是“直接抓”，而是：

> 以受控、可审计、可验证的方式请求真实颜色块抓取能力。

## 7. 第二步：从模板创建 App

仓库要求 Agentic App 必须从模板开始。

创建新 App 的命令是：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
python scripts/create_agentic_app.py color_block_grasper_agent \
  --description "Template-derived Agentic App that orchestrates real color block detection, pick, and place capabilities through Agentic OS."
```

本示例已经创建好了。你可以检查它是否保留模板来源：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
python scripts/check_agentic_app_uses_template.py agentic_apps/color_block_grasper_agent
```

为什么必须从模板开始？

因为模板确保每个 App 都有统一结构：

```text
README.md
app.yaml
main.py
prompts/system.md
storage/.gitkeep
tests/
workflows/default.yaml
```

统一结构的好处是 Runtime、测试脚本和审计工具都知道去哪里找入口、权限和测试。

## 8. 第三步：写 app.yaml

`app.yaml` 是 App 的权限申请表。本例的核心内容如下：

```yaml
name: color_block_grasper_agent
version: 0.1.0
description: Template-derived Agentic App that orchestrates real color block detection, pick, and place capabilities through Agentic OS.
entrypoint: main:run
permissions:
  - llm.external.call
  - robot.state.read
  - perception.capture
  - perception.detect.color_block
  - perception.center.color_block
  - perception.verify.color_block_held
  - arm.state.read
  - arm.move.named
  - gripper.control
  - manipulation.pick.color_block
  - manipulation.place.color_block
  - human.ask
  - memory.write
  - memory.read
  - storage.read
  - storage.write
  - report.say
required_capabilities:
  - agenticos.runtime.llm_chat
  - llm.chat
  - robot.get_state
  - perception.capture_photo
  - perception.center_color_block
  - perception.detect_color_block
  - perception.verify_held_color_block
  - arm.get_state
  - arm.move_named
  - manipulation.pick_color_block
  - manipulation.place_color_block
  - human.ask
  - report.say
resources:
  - camera
  - arm
  - gripper
  - color_block_detector
  - color_block_centering
  - held_color_block_verifier
  - manipulation_backend
safety_policy:
  allow_autonomous_navigation: false
  allow_manipulation: true
  require_human_confirmation_for:
    - manipulation.pick_color_block
    - manipulation.place_color_block
    - gripper.set
    - arm.move_named
runtime_limits:
  max_concurrent_tasks: 1
  max_retries_per_skill: 0
  max_memory_write_per_task: 20
  llm_planning_enabled: true
  llm_planning_provider: agenticos.runtime.llm_chat
```

理解这些字段：

| 字段 | 含义 |
| --- | --- |
| `name` | App 名字，必须和目录语义一致 |
| `entrypoint` | Runtime 加载哪个函数，本例是 `main:run` |
| `permissions` | App 被授予的权限 |
| `required_capabilities` | App 需要 Runtime 提供哪些能力 |
| `resources` | 任务会占用哪些硬件或逻辑资源 |
| `safety_policy` | 这个 App 允许哪些风险，哪些动作必须人工确认 |
| `runtime_limits` | 并发、重试、memory 写入和 LLM planning 限制 |

第一性原理解释：

```text
如果一个 App 没有在 manifest 里声明权限，它就不应该偷偷调用对应能力。
如果一个动作会让真实机械臂移动，它就必须出现在安全策略和审计路径里。
```

## 9. 第四步：定义入口函数 main.py

每个 Agentic App 的入口形状是：

```python
from agentic_runtime.sdk import AgentContext


async def run(ctx: AgentContext, **kwargs):
    ...
```

`ctx` 可以理解成 Runtime 给 App 的“安全遥控器”。App 不直接拿 ROS2，不直接拿硬件，只能通过 `ctx` 请求能力。

本例开头是：

```python
from __future__ import annotations

import asyncio
from typing import Any

from agentic_runtime.sdk import AgentContext


APP_ID = "color_block_grasper_agent"
PLAN_SCHEMA_VERSION = "1.0"
HOLD_STABILITY_DELAY_S = 2.0
ALLOWED_COLORS = {"red", "green", "blue", "yellow"}
CONFIRM_ANSWER = "CONFIRM"
```

这些常量背后的含义：

| 常量 | 作用 |
| --- | --- |
| `PLAN_SCHEMA_VERSION` | 只接受当前版本的 LLM plan |
| `HOLD_STABILITY_DELAY_S` | 夹住后等 2 秒再复检，防止刚夹住就滑落 |
| `ALLOWED_COLORS` | LLM 不能发明颜色，例如 purple 会被拒绝 |
| `CONFIRM_ANSWER` | 真实操作必须人工明确输入 `CONFIRM` |

入口函数第一步读取自然语言：

```python
task_text = str(kwargs.get("task_text") or kwargs.get("message") or kwargs.get("text") or "").strip()
steps: list[dict[str, Any]] = []

if not task_text:
    return await _finish_failure(... COLOR_BLOCK_LLM_PLAN_REQUIRED ...)
```

这里有个关键设计：App 不接受 `kwargs.get("color")` 这种结构化捷径。颜色和目标必须来自 Runtime LLM 的受约束计划，并经过校验。这样可以防止外部绕过自然语言计划和风险识别。

## 10. 第五步：LLM 只能做计划，不能控制机器人

本例用系统 LLM facade：

```python
result = await ctx.llm.chat_json(
    system_prompt=_system_prompt(),
    user_prompt=f"User task: {task_text}",
    timeout_s=30,
)
```

这句话非常重要：

> App 调用的是 `ctx.llm.chat_json`，不是 OpenAI、LiteLLM 或 vLLM SDK。

原因是 LLM provider、API key、重试、模型选择、日志都属于 Runtime。App 不能自己读密钥，也不能自己创建模型客户端。

LLM 必须返回一个原始 JSON object，例如：

```json
{
  "schema_version": "1.0",
  "planner_mode": "llm",
  "target_color": "red",
  "place_target": "left_tray",
  "requires_manipulation": true,
  "needs_confirmation": true,
  "steps": [
    "prepare_arm_pose",
    "center_color_block",
    "detect_color_block",
    "capture_evidence",
    "pick_color_block",
    "reset_arm_home_holding_gripper",
    "post_pick_verify",
    "place_color_block"
  ],
  "risk_class": "controlled_manipulation",
  "user_summary": "Pick the red color block and place it on the left tray."
}
```

注意：这里没有关节角、舵机 pulse、ROS2 topic、Nav2 goal。LLM 只输出任务级计划。

## 11. 第六步：确定性校验 LLM 输出

LLM 输出不能直接执行。`_validate_plan(plan)` 会逐项检查：

```python
required = [
    "schema_version",
    "planner_mode",
    "target_color",
    "place_target",
    "requires_manipulation",
    "needs_confirmation",
    "steps",
    "risk_class",
    "user_summary",
]
```

主要约束：

| 字段 | 规则 | 错误结果 |
| --- | --- | --- |
| `schema_version` | 必须是 `"1.0"` | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `planner_mode` | 必须是 `"llm"` | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `target_color` | 只能是 `red/green/blue/yellow` | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `place_target` | 必须是非空字符串 | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `requires_manipulation` | 必须是 `true` | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `needs_confirmation` | 必须是 bool | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `steps` | 必须完全等于固定步骤列表 | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `risk_class` | 必须在允许集合中 | `COLOR_BLOCK_LLM_PLAN_INVALID` |
| `user_summary` | 必须是非空字符串 | `COLOR_BLOCK_LLM_PLAN_INVALID` |

这体现了一个原则：

> LLM 负责理解语言，App 负责确定性验证，Runtime 负责授权和执行。

## 12. 第七步：把 plan 转成内部 task

校验通过后，App 调用 `_task_from_plan(...)`，把 plan 变成内部 task 字典：

```python
{
    "task_text": task_text,
    "planner_mode": "llm",
    "plan": dict(plan),
    "color": color,
    "target_color": color,
    "place_target": str(plan["place_target"]),
    "requires_manipulation": True,
    "needs_confirmation": bool(plan["needs_confirmation"]),
    "evidence_label": str(plan.get("evidence_label") or f"{color}_block_grasp"),
    "timeout_s": int(plan.get("timeout_s") or 180),
    "target": str(plan.get("target") or "workspace"),
    "risk_class": str(plan["risk_class"]),
    "user_summary": str(plan["user_summary"]),
    "steps": list(plan["steps"]),
}
```

这个 task 不直接控制机器人。它只是把后续每一步需要的参数放在一起，比如颜色、目标位置、证据标签、超时时间。

## 13. 第八步：校验 manifest 权限和策略

`_validate_policy(ctx, task)` 会检查 app.yaml 是否授予了必要权限：

```python
required_permissions = [
    "perception.detect.color_block",
    "perception.center.color_block",
    "perception.capture",
    "perception.verify.color_block_held",
    "manipulation.pick.color_block",
    "manipulation.place.color_block",
    "human.ask",
]
```

如果缺少权限，返回：

```text
COLOR_BLOCK_CAPABILITY_UNAVAILABLE
```

它还会检查：

```text
requires_manipulation 必须为 true
needs_confirmation 必须为 true
```

为什么这一步不交给 LLM？

因为 LLM 的输出不可信。权限和安全策略必须由确定性代码和 Runtime enforced policy 处理。

## 14. 第九步：固定状态机，不让 LLM 随便改流程

本例的固定执行顺序可以在 `workflows/default.yaml` 看到：

```yaml
steps:
  - record_context
  - check_robot
  - check_arm_gripper
  - human_confirmation
  - prepare_arm_pose
  - center_color_block
  - detect_color_block
  - capture_evidence
  - pick_color_block
  - reset_arm_home_holding_gripper
  - post_pick_gripper_state
  - capture_post_pick_evidence
  - post_pick_verify
  - capture_post_pick_stability_evidence
  - post_pick_stability_verify
  - place_color_block
  - remember_result
  - write_result
  - report_result
```

把它画成流程图：

```text
输入自然语言
  -> LLM JSON plan
  -> plan 校验
  -> policy 校验
  -> 写开始记录
  -> 人工确认
  -> 检查机器人和机械臂
  -> 机械臂回 arm_home
  -> 视觉对中颜色块
  -> 重新检测颜色块
  -> 拍抓取前证据
  -> 执行抓取
  -> 夹爪保持闭合，机械臂回 arm_home
  -> 拍抓取后证据
  -> 验证确实夹住
  -> 等 2 秒再验证
  -> 放置或保持夹住
  -> 写 memory/storage
  -> report.say
```

为什么要固定状态机？

因为真实机器人不能让 LLM 临时决定“跳过验证”“直接抓取”“多试几次”。流程必须是可审计、可测试、可解释的。

## 15. 第十步：所有机器人能力都通过 Runtime skill 调用

本例封装了一个通用 helper：

```python
async def _call_skill(
    ctx: AgentContext,
    steps: list[dict[str, Any]],
    name: str,
    skill_name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    call_args = dict(args)
    kernel_timeout_s = int(call_args.pop("_kernel_timeout_s", call_args.get("timeout_s") or 10))
    result = await ctx.kernel.skill.call(skill_name, call_args, timeout_s=kernel_timeout_s)
    step = _step(name, skill_name, result)
    steps.append(step)
    return step
```

所以 App 调用的是：

```python
await ctx.kernel.skill.call("perception.detect_color_block", {...})
await ctx.kernel.skill.call("manipulation.pick_color_block", {...})
await ctx.kernel.skill.call("perception.verify_held_color_block", {...})
```

不是：

```text
ROS2 client
MoveIt client
Nav2 client
servo publisher
camera subscriber
```

关键 system skills：

| Runtime skill | 作用 | 类型 |
| --- | --- | --- |
| `robot.get_state` | 检查机器人状态 | system skill |
| `arm.get_state` | 检查机械臂和夹爪状态 | system skill |
| `arm.move_named` | 移动到 allowlisted 姿态，如 `arm_home` | system skill |
| `perception.center_color_block` | 视觉对中颜色块 | ROS2 service bridge |
| `perception.detect_color_block` | 检测颜色块并返回像素/深度/相机坐标 | ROS2 service bridge |
| `perception.capture_photo` | 保存图像证据 | system skill |
| `manipulation.pick_color_block` | 执行颜色块抓取 | ROS2 action bridge |
| `perception.verify_held_color_block` | 验证颜色块真的在夹爪中 | ROS2 service bridge |
| `manipulation.place_color_block` | 放置或保持夹住 | ROS2 action bridge |
| `human.ask` | 请求人确认 | system skill |
| `report.say` | 向用户报告 | system skill |

## 16. 第十一步：打开 system skill 黑盒

教学时不能只说“这里调用了 system skill”。那样学生会知道边界，却不知道机器人到底怎么动。

更好的讲法是分两层：

```text
App 层必须这样写：
  await ctx.kernel.skill.call("manipulation.pick_color_block", args)

教学讲解必须继续往下解释：
  Runtime 怎样查 skill manifest
  manifest 怎样映射到 ROS2 service/action
  bridge node 怎样处理图像、深度、坐标、IK、舵机和验证
```

所以这节专门把 `color_block_grasper_agent` 背后的 system skill 展开讲。

### 16.1 从 App 调用到 ROS2 bridge 的完整链路

以检测红色颜色块为例，App 代码只看到：

```python
await ctx.kernel.skill.call(
    "perception.detect_color_block",
    {
        "color": "red",
        "target": "workspace",
        "evidence_label": "red_block_grasp",
        "timeout_s": 30,
    },
)
```

真实链路是：

```text
Agent App
  -> ctx.kernel.skill.call("perception.detect_color_block", args)
  -> Runtime 读取 system_skills/perception.detect_color_block/SKILL.md
  -> Runtime 校验 input_schema
  -> Runtime 检查 permission: perception.detect.color_block
  -> Runtime 获取 resource locks: camera, color_block_detector
  -> Runtime 做 safety/timeouts/audit/syscall 记录
  -> Runtime ROS2 client 调 /agentic/perception/detect_color_block
  -> inspection_bridge_node.py 接收 service request
  -> bridge 从 ROS2 图像/depth/CameraInfo topic 取最新帧
  -> bridge 做颜色分割、深度估计、相机坐标反投影
  -> bridge 写 evidence 图片和 JSON metadata
  -> Runtime 归一化结果返回给 App
```

对应关系：

| App 调用的 skill | Skill manifest | Bridge 接口 | Bridge 代码 |
| --- | --- | --- | --- |
| `perception.center_color_block` | `system_skills/perception.center_color_block/SKILL.md` | `/agentic/perception/center_color_block` service | `inspection_bridge_node.py::_center_color_block()` |
| `perception.detect_color_block` | `system_skills/perception.detect_color_block/SKILL.md` | `/agentic/perception/detect_color_block` service | `inspection_bridge_node.py::_detect_color_block()` |
| `perception.verify_held_color_block` | `system_skills/perception.verify_held_color_block/SKILL.md` | `/agentic/perception/verify_held_color_block` service | `inspection_bridge_node.py::_verify_held_color_block()` |
| `manipulation.pick_color_block` | `system_skills/manipulation.pick_color_block/SKILL.md` | `/agentic/manipulation/pick_color_block` action | `manipulation_bridge_node.py::execute_pick_color_block()` |
| `manipulation.place_color_block` | `system_skills/manipulation.place_color_block/SKILL.md` | `/agentic/manipulation/place_color_block` action | `manipulation_bridge_node.py::execute_place_color_block()` |

一句话总结：

```text
App 只发“我要检测/抓取红块”这个受控请求；
Runtime 决定这个请求有没有资格执行；
bridge 才真正接触 ROS2 和硬件。
```

### 16.2 `perception.detect_color_block` 内部：红块是怎么被看见的？

检测代码在：

```text
ros2_bridge_src/agentic_capability_bridge/agentic_capability_bridge/inspection_bridge_node.py
  _detect_color_block()
  _segment_color()
  _estimate_depth()
  _depth_pixel_to_camera()
```

它需要三类 ROS2 输入：

| 输入 | profile 中的 topic | 用途 |
| --- | --- | --- |
| RGB 图像 | `/depth_cam/rgb0/image_raw`，fallback `/camera/color/image_raw` | 找颜色块 |
| Depth 图像 | `/depth_cam/depth0/image_raw`，fallback `/camera/depth/image_raw` | 估计距离 |
| CameraInfo | `/depth_cam/depth0/camera_info`、`/camera/color/camera_info`、`/depth_cam/rgb0/camera_info` | 像素坐标转相机三维坐标 |

这些帧必须足够新鲜：

```yaml
frame_freshness_s: 5.0
```

如果没有新鲜 RGB，返回：

```text
CAMERA_UNAVAILABLE
```

如果没有 depth，返回：

```text
DEPTH_UNAVAILABLE
```

如果没有 CameraInfo，返回：

```text
CAMERA_INFO_UNAVAILABLE
```

#### 图像编码转换

bridge 先把 ROS2 `sensor_msgs/Image` 转成 OpenCV 图像。支持的 RGB 编码包括：

```text
bgr8
rgb8
mono8 / 8UC1
bgra8
rgba8
```

depth 支持：

```text
16UC1 / mono16  -> 毫米，后面除以 1000 变成米
32FC1           -> 已经是米
```

不支持的编码会返回：

```text
CAPTURE_ENCODING_UNSUPPORTED
DEPTH_ENCODING_UNSUPPORTED
```

#### LAB 颜色分割

红色阈值来自 robot profile：

```yaml
color_block:
  lab_ranges:
    red:
      min: [0, 152, 108]
      max: [255, 255, 255]
```

检测 pipeline 是：

```text
原始 BGR 图像
  -> resize 到 1/2 尺寸
  -> GaussianBlur(kernel=3x3, sigma=3)
  -> BGR 转 LAB
  -> cv2.inRange(lab, min, max)
  -> erode(3x3)
  -> dilate(3x3)
  -> findContours(RETR_EXTERNAL)
  -> contourArea * 4.0
  -> minEnclosingCircle
  -> ROI 和面积过滤
  -> 选择面积最大的候选
```

为什么 `area * 4.0`？

因为图像先缩小到原来宽高的一半，面积会变成原来的四分之一。乘 4 是为了把面积换回原图尺度，方便阈值和证据解释。

检测 ROI 主要参数：

```yaml
detect_roi_x_max_ratio: 0.78
detect_roi_y_min_ratio: 0.08
min_area_px: 50
```

意思是：

```text
center_x 必须在 [0, 0.78 * image_width] 内
center_y 必须在 [0.08 * image_height, image_height] 内
area_px 必须 >= 50
```

这能过滤掉边缘和背景上的噪声。

#### 深度估计

检测到颜色块圆心 `(u, v)` 和半径 `r` 后，bridge 会在 depth 图上取一个 ROI：

```text
roi_radius = max(5 px, round(r * 1.0))
```

profile 参数：

```yaml
roi_radius_px: 5
depth_roi_radius_scale: 1.0
object_radius_compensation_m: 0.02
depth_error_compensation_m: 0.025
max_distance_m: 0.38
```

计算过程：

```text
1. 取圆心附近 depth ROI
2. 过滤无效深度：0、NaN、过大值
3. 16UC1 按毫米转米，32FC1 直接按米
4. depth_m = valid_depth_mean
5. depth_m += 0.02
6. depth_m += 0.025
7. 如果 depth_m > 0.38，认为太远，返回 DEPTH_INVALID
```

这些补偿不是 App 层参数，而是 bridge profile 里的机器人标定/经验参数。

#### 像素反投影到相机坐标

CameraInfo 里有相机内参：

```text
fx = K[0]
fy = K[4]
cx = K[2]
cy = K[5]
```

像素点 `(u, v)` 和深度 `Z` 转成相机坐标：

```text
X = (u - cx) * Z / fx
Y = (v - cy) * Z / fy
Z = depth_m
```

所以 detection 最终会包含：

```json
{
  "center_px": [400.0, 360.0],
  "radius_px": 28.0,
  "depth_m": 0.30,
  "camera_position_m": [0.04, 0.06, 0.30]
}
```

`camera_position_m` 是后续抓取规划的核心输入。

### 16.3 `perception.center_color_block` 内部：为什么要视觉对中？

对中代码在：

```text
inspection_bridge_node.py::_center_color_block()
```

App 只请求：

```python
perception.center_color_block(color="red", target="workspace")
```

bridge 内部做的是低速视觉伺服。目标不是“抓”，而是先把颜色块移动到相机图像中更适合抓取的位置。

关键 profile 参数：

```yaml
center_target_x_ratio: 0.52
center_target_y_ratio: 0.78
center_tolerance_ratio: 0.045
center_base_start_pulse: 500
center_pitch_start_pulse: 188
center_base_pulse_limits: [440, 560]
center_pitch_pulse_limits: [120, 260]
center_base_gain: -100.0
center_pitch_gain: 50.0
center_max_servo_step: 8
center_max_iterations: 18
center_servo_duration_s: 0.08
center_settle_s: 0.20
```

每一轮循环：

```text
1. 等一张新 RGB 图像
2. 用同样的 LAB 分割找到目标颜色块
3. 算颜色块中心相对目标点的误差
4. 根据误差调整 servo1 和 servo4 的 pulse
5. 等待画面稳定
6. 最多迭代 18 次
```

误差定义：

```text
dx = center_x / image_width  - 0.52
dy = center_y / image_height - 0.78
```

停止条件：

```text
abs(dx) <= 0.045
abs(dy) <= 0.045
```

控制量：

```text
base_delta  = clip(dx  * -100.0, -8, 8)
pitch_delta = clip(-dy *   50.0, -8, 8)
```

更新 pulse：

```text
base_pulse  = clip(base_pulse  + base_delta,  440, 560)
pitch_pulse = clip(pitch_pulse + pitch_delta, 120, 260)
```

发布到 ROS2：

```text
topic: /servo_controller
type:  servo_controller_msgs/msg/ServosPosition

duration: 0.08
position_unit: "pulse"
position:
  - {id: 1, position: base_pulse}
  - {id: 4, position: pitch_pulse}
```

一个数字例子：

```text
image_width = 640
image_height = 480
检测中心 = (400, 410)
目标中心 = (0.52*640, 0.78*480) = (332.8, 374.4)

dx = 400/640 - 0.52 = 0.105
dy = 410/480 - 0.78 = 0.074

base_delta = clip(0.105 * -100, -8, 8) = -8
pitch_delta = clip(-0.074 * 50, -8, 8) = -3

base_pulse: 500 -> 492
pitch_pulse: 188 -> 185
```

如果 `/servo_controller` 没有订阅者，返回：

```text
COLOR_BLOCK_ALIGNMENT_UNAVAILABLE
```

如果迭代到超时还没对中，返回：

```text
COLOR_BLOCK_ALIGNMENT_FAILED
```

### 16.4 `manipulation.pick_color_block` 内部：三维点怎么变成抓取动作？

抓取代码在：

```text
manipulation_bridge_node.py
  execute_pick_color_block()
  _plan_color_block_pick()
  _camera_to_arm_position()
  _solve_ik()
  _execute_pick_motion()
```

App 只传入：

```json
{
  "color": "red",
  "target": "workspace",
  "detection": {
    "color": "red",
    "camera_position_m": [0.04, 0.06, 0.30]
  },
  "evidence": {}
}
```

bridge 先做安全前置检查：

```text
detection_json 必须是合法 JSON object
detection.color 必须等于 request.color
detection.camera_position_m 必须存在，长度 >= 3
/servo_controller 必须有 subscriber
/kinematics/get_current_pose 必须可用
/kinematics/set_pose_target 必须可用
当前没有 active arm action
```

任何一项失败，都不会动机械臂。

#### 相机坐标转机械臂坐标

检测给的是相机坐标：

```text
P_camera = [X_camera, Y_camera, Z_camera]
```

但机械臂需要的是机械臂/world 坐标。bridge 先读取当前末端位姿：

```text
/kinematics/get_current_pose -> endpoint pose
```

然后把 pose 转成 4x4 齐次矩阵：

```text
T_world_hand
```

profile 里有手眼外参：

```yaml
hand2cam_tx_m: -0.101
hand2cam_ty_m: 0.0
hand2cam_tz_m: 0.037
```

代码里的手眼矩阵是：

```text
T_hand_camera =
[[ 0,  0,  1, tx],
 [-1,  0,  0, ty],
 [ 0, -1,  0, tz],
 [ 0,  0,  0,  1]]
```

坐标变换：

```text
T_camera_object = identity with translation P_camera
T_world_object = T_world_hand @ T_hand_camera @ T_camera_object
arm_position = translation(T_world_object)
```

然后加抓取补偿：

```yaml
pick_x_offset_m: 0.012
pick_y_offset_m: 0.027
pick_z_offset_m: 0.094
```

也就是：

```text
pick_x = arm_x + 0.012
pick_y = arm_y + 0.027
pick_z = arm_z + 0.094
```

这些 offset 是桥接层的机器人标定参数，不是 App 自己算出来的。

#### 工作空间检查

profile 规定抓取点必须在：

```yaml
workspace_bounds_m:
  x: [0.12, 0.32]
  y: [-0.18, 0.18]
  z: [0.03, 0.36]
```

如果抓取点超出范围，bridge 抛错，action 返回：

```text
COLOR_BLOCK_PICK_FAILED
```

它不会尝试“勉强抓一下”。这是物理安全边界。

#### IK 求解

bridge 会规划三个位置：

```text
pick_position     = [x, y, z]
pregrasp_position = [x, y, z + 0.04]
lift_position     = [x, y, z + 0.08]
```

profile：

```yaml
pregrasp_height_m: 0.04
lift_height_m: 0.08
near_z_threshold_m: 0.20
pick_pitch_near: 76.0
pick_pitch_far: 30.0
pitch_range_min: -180.0
pitch_range_max: 180.0
pitch_resolution: 1.0
```

pitch 选择：

```text
如果 pick_z < 0.20，pitch = 76.0
否则 pitch = 30.0
```

每个位置都调用：

```text
/kinematics/set_pose_target
  position = [x, y, z]
  pitch = selected pitch
  pitch_range = [-180.0, 180.0]
  resolution = 1.0
```

返回至少 5 个 servo pulse：

```text
servo1..servo5
```

如果 IK 失败，bridge 返回失败，不发布抓取序列。

### 16.5 抓取动作内部：servo pulse 序列到底是什么？

当前 profile：

```yaml
pick_execution_strategy: ik_color_block_pick
gripper_open: 150
gripper_close: 650
pick_move_duration_s: 2.6
pick_settle_s: 3.2
```

因为策略是 `ik_color_block_pick`，所以使用 IK 生成的：

```text
pregrasp_pulse
pick_pulse
lift_pulse
```

抓取阶段如下：

| 阶段 | feedback status | 发布的 pulse | duration | 等待 |
| --- | --- | --- | --- | --- |
| 打开夹爪 | `opening_gripper` | `[(10, 150)]` | `0.6s` | `0.7s` |
| 只对齐底座 | `aligning_base` | `[(1, pregrasp[0]), (10, 150)]` | `0.8s` | `0.9s` |
| 到预抓取位 | `moving_pregrasp` | `servo1..5 = pregrasp`, `servo10=150` | `1.3s` | `1.4s` |
| 下探到抓取位 | `moving_pick` | `servo1..5 = pick`, `servo10=150` | `2.6s` | `3.2s` |
| 闭合夹爪 | `closing_gripper` | `[(10, 650)]` | `0.8s` | `1.4s` |
| 抬升 | `lifting` | `servo1..5 = lift`, `servo10=650` | `1.0s` | `1.0s` |
| 抓后复位 | `resetting_after_pick` | `[(1,500),(2,720),(3,100),(4,150),(5,500),(10,650)]` | `1.2s` | `1.4s` |

bridge 发布的是：

```text
servo_controller_msgs/msg/ServosPosition

duration: 例如 2.6
position_unit: "pulse"
position:
  - {id: 1, position: ...}
  - {id: 2, position: ...}
  - {id: 3, position: ...}
  - {id: 4, position: ...}
  - {id: 5, position: ...}
  - {id: 10, position: ...}
```

发布前会检查 pulse 范围：

```text
servo 1..5: [0, 1000]
servo 10 : [150, 760]
```

所以教学时要讲清楚：

```text
App 没有算 pulse。
App 没有发布 /servo_controller。
bridge 根据 detection、手眼标定和 IK 算 pulse。
bridge 在安全范围内发布 pulse。
Runtime 负责调用前的权限、资源锁和审计。
```

### 16.6 `perception.verify_held_color_block` 内部：怎么证明真的夹住？

验证代码在：

```text
inspection_bridge_node.py::_verify_held_color_block()
```

它只在夹爪附近的 ROI 里找目标颜色，而不是全图找红色。

profile：

```yaml
held_verify_roi_x_min_ratio: 0.20
held_verify_roi_x_max_ratio: 0.92
held_verify_roi_y_min_ratio: 0.72
held_verify_roi_y_max_ratio: 1.0
held_verify_min_area_px: 80
held_verify_min_confidence: 0.001
held_verify_pre_pick_exclusion_radius_px: 45
held_verify_min_radius_ratio_vs_pre_pick: 1.15
held_verify_min_depth_delta_m: 0.09
held_verify_min_center_y_ratio: 0.82
held_verify_min_bottom_y_ratio: 0.90
```

含义：

| 条件 | 为什么需要 |
| --- | --- |
| ROI 在图像下方夹爪区域 | 避免把桌面上的红块当成已夹住 |
| 最小面积 80 px | 过滤小噪点 |
| 与 pre-pick 中心距离大于 45 px | 防止仍在原桌面位置 |
| 抓后半径 / 抓前半径 >= 1.15 | 被夹起来后通常更靠近相机，看起来更大 |
| depth delta >= 0.09m | 抓后深度应比抓前更近 |
| center_y_ratio >= 0.82 | 候选中心要足够靠近夹爪区域 |
| bottom_y_ratio >= 0.90 | 候选底部要接近夹爪口 |

验证逻辑可以简化写成：

```text
verified_held =
  observation exists
  and confidence >= 0.001
  and not overlaps_pre_pick_detection
  and radius_ratio_vs_pre_pick >= 1.15
  and depth_delta_m >= 0.09
  and position_confirms_gripper_roi
```

如果失败，bridge 会返回具体原因，例如：

```text
held verification radius ratio 1.02 below 1.15
held verification depth delta 0.034m below 0.090m
verification candidate overlaps the pre-pick tabletop detection
```

这里要提醒学生区分两层判定：

```text
bridge 层：
  根据当前 robot profile 和图像/depth 证据计算 verified_held。

App 层：
  不重新做图像算法，但会检查 verified_held、target_color、candidate、
  size_confirms_lift、no pre-pick overlap、position_confirms_gripper_roi、
  evidence image/metadata 等字段。
```

如果某个真实部署在 post-reset 姿态下把 depth delta 只作为证据而不是硬门槛，也必须由 bridge 或 verifier 以结构化字段表达清楚，并返回可信的 `verified_held=true`。App 不能看到 `pick action success=true` 后自己宣布成功。

这就是为什么本 App 不能只相信 `pick` action 的 `success=true`。真实成功需要独立视觉证据。

### 16.7 `manipulation.place_color_block` 内部：放下还是继续夹住？

App 的 plan 里有：

```text
place_target
```

如果 `place_target` 是下面这些值：

```text
hold_position
held
lifted
keep_holding
```

bridge 不打开夹爪，直接返回：

```json
{
  "held": true,
  "released": false
}
```

如果是具体放置目标，默认放置序列是：

| step | positions | duration |
| --- | --- | --- |
| 1 | `[1=500,2=535,3=170,4=220,5=500,10=650]` | `1.5s` |
| 2 | `[1=500,2=160,3=400,4=350,5=500,10=650]` | `1.5s` |
| 3 | `[10=150]` | `1.0s` |
| 4 | `[1=500,2=667,3=21,4=188,5=500,10=150]` | `1.0s` |

其中：

```text
servo10=650 表示保持闭合
servo10=150 表示打开夹爪
```

### 16.8 给学生的讲解模板

课堂上可以这样讲：

```text
我们在 App 里只调用 system skill，是为了保持权限、安全和审计边界。
但 system skill 不是魔法。

以抓红块为例：
1. LLM 只把“红色颜色块”变成 JSON plan。
2. App 校验 plan、权限和人工确认。
3. detect skill 在 bridge 里读取 RGB、depth、CameraInfo。
4. bridge 用 LAB 阈值分割红色，找最大候选。
5. bridge 用 depth ROI 和相机内参算 camera_position_m。
6. center skill 用视觉误差调 servo1/servo4，让目标进入抓取区域。
7. pick skill 把 camera_position_m 经手眼矩阵转成机械臂坐标。
8. bridge 加抓取 offset，检查 workspace bounds。
9. bridge 调 IK service 得到 pregrasp/pick/lift 三组 pulse。
10. bridge 按 open、pregrasp、pick、close、lift、reset 发布 servo pulse。
11. App 不把运动完成当成功，而是调用 verify skill。
12. verify skill 在夹爪 ROI 里用颜色、半径、深度、位置和非重叠条件证明确实夹住。
13. 只有二次验证通过，App 才写 memory/storage/report 并返回 success=true。
```

这既保留了 Agentic App 的正确架构边界，也把真实机器人实现细节讲清楚了。

## 17. 第十二步：为什么抓取前要先对中？

真实机器人视觉会受相机视角、物体位置、深度噪声影响。如果目标颜色块不在合适视野位置，后续 3D 定位和抓取会更不稳定。

所以本例先调用：

```python
perception.center_color_block
```

它的任务是让 bridge 用低速视觉伺服把目标颜色块移动到更适合抓取的图像区域。App 不知道舵机怎么动，也不计算控制量。App 只请求：

```python
{
    "color": task["color"],
    "target": task["target"],
    "evidence_label": f"{task['evidence_label']}_center",
    "timeout_s": ...
}
```

如果对中失败，App 返回结构化错误，而不是硬抓。

## 18. 第十三步：检测结果必须包含抓取需要的字段

`perception.detect_color_block` 成功后，App 还会检查检测数据：

```python
if str(detection.get("color") or "").lower() != str(task["color"]).lower():
    fail

camera_position = detection.get("camera_position_m")
center_px = detection.get("center_px")
confidence = detection.get("confidence")
```

一个合格的 detection 大概长这样：

```json
{
  "kind": "color_block_detection",
  "color": "red",
  "target": "workspace",
  "confidence": 0.37,
  "center_px": [400.0, 360.0],
  "radius_px": 28.0,
  "depth_m": 0.30,
  "camera_position_m": [0.04, 0.06, 0.30],
  "evidence_image_path": "/opt/agentic/var/evidence/color_block/...",
  "evidence_metadata_path": "/opt/agentic/var/evidence/color_block/..."
}
```

关键字段含义：

| 字段 | 含义 |
| --- | --- |
| `color` | 检测到的颜色，必须等于 plan 的目标颜色 |
| `center_px` | 颜色块在图像中的中心像素 |
| `confidence` | 检测置信度或颜色区域质量 |
| `camera_position_m` | 颜色块在相机坐标系中的三维位置，单位米 |
| `evidence_*_path` | 证据文件路径，用于审计和调试 |

如果这些字段缺失，App 返回：

```text
COLOR_BLOCK_DETECTION_INVALID
```

## 19. 第十四步：抓取动作成功不等于任务成功

很多新手会犯这个错误：

```text
机械臂动完了 -> 任务成功
```

本例明确不这样做。

`manipulation.pick_color_block` 的 `success=true` 只能说明抓取动作执行完。它不能证明颜色块真的被夹住。

所以 App 抓取后立即：

```text
1. 调 arm.move_named 回 arm_home，同时 bridge 保持夹爪闭合
2. 调 arm.get_state 读取夹爪状态
3. 调 perception.capture_photo 拍抓取后证据
4. 调 perception.verify_held_color_block 做独立视觉验证
5. 等 2 秒
6. 再拍一次图
7. 再验证一次
```

只有验证结果证明：

```text
verified_held == true
target_color 匹配
held candidate 存在
不与抓取前桌面检测重叠
位置在夹爪 ROI 中
大小/位置证据支持已经被夹住
```

App 才会最终返回成功。

这体现了非常重要的机器人原则：

> 执行动作不是证明结果。真实结果必须由独立证据验证。

## 20. 第十五步：失败时返回结构化错误

本例使用 `_finish_failure(...)` 统一失败格式。典型结果：

```json
{
  "schema_version": "1.0",
  "success": false,
  "app_id": "color_block_grasper_agent",
  "planner_mode": "llm",
  "task_text": "把红色颜色块夹到左边托盘",
  "error_code": "MANIPULATION_BACKEND_UNAVAILABLE",
  "reason": "real color block pick backend is unavailable or failed",
  "missing": ["manipulation.pick_color_block"],
  "next_action": "Expose /agentic/manipulation/pick_color_block through the Agentic manipulation bridge.",
  "steps": [],
  "syscall_ids": [],
  "audit_ids": []
}
```

为什么要有 `missing` 和 `next_action`？

因为本科生调试机器人时最痛苦的是“不知道为什么没动”。结构化错误能直接告诉你：

```text
缺哪个后端
下一步应该启动哪个 bridge
是 LLM 问题、权限问题、相机问题、机械臂问题，还是验证失败
```

## 21. 第十六步：成功时写 memory、storage 和 report

成功后，App 会把结果写到 Runtime 管理的 memory 和 storage：

```python
memory = await ctx.kernel.memory.remember(
    result,
    key=f"{ctx.session_id}:color-block-result",
    tags=["color_block", "evidence"],
    timeout_s=5,
)

storage = await ctx.kernel.storage.write(
    f"color_block_grasper_agent/{ctx.session_id}_result.json",
    result,
    timeout_s=5,
)
```

然后报告：

```python
await ctx.kernel.skill.call(
    "report.say",
    {"message": f"Color block task completed for {task['color']} -> {task['place_target']}."},
)
```

为什么不只 `print()`？

因为 Runtime 需要统一收集任务结果、审计 ID、证据路径和用户报告。`print()` 只是临时调试，不是系统级输出。

## 22. App 私有 skill：find_best_block

目录中还有一个 App 私有 skill：

```text
skills/find_best_block/SKILL.md
skills/find_best_block/impl.py
```

它叫：

```text
app.find_best_block
```

作用是从候选颜色块中选最好的一个。它只处理已经传进来的候选数据：

```python
def run(args: dict[str, Any], context=None) -> dict[str, Any]:
    candidates = args.get("candidates")
    ...
    index, selected = max(indexed, key=score)
    return {"success": True, "selected": selected, "index": index}
```

它的评分逻辑是：

```text
优先 confidence 高
其次更靠近图像中心
```

注意它不动机器人、不读 ROS2、不抓取。它是安全的 app-scope helper。

这说明 App 可以有自己的小工具，但危险机器人动作必须走 system skill 和 Runtime。

## 23. 写自己的 Agentic App：最小模板

如果你要开发一个新 App，比如 `desk_checker_agent`，流程如下。

创建目录：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
python scripts/create_agentic_app.py desk_checker_agent \
  --description "Inspect a desk area through Agentic OS Runtime capabilities."
```

编辑 `agentic_apps/desk_checker_agent/app.yaml`：

```yaml
name: desk_checker_agent
version: 0.1.0
description: Inspect a desk area through Agentic OS Runtime capabilities.
entrypoint: main:run
permissions:
  - robot.state.read
  - perception.capture
  - human.ask
  - memory.write
  - storage.write
  - report.say
required_capabilities:
  - robot.get_state
  - perception.capture_photo
  - human.ask
  - report.say
safety_policy:
  allow_autonomous_navigation: false
  allow_manipulation: false
  require_human_confirmation_for: []
  forbidden_zones: []
  max_task_duration_s: 60
runtime_limits:
  max_concurrent_tasks: 1
  max_retries_per_skill: 0
  max_memory_write_per_task: 4
  llm_planning_enabled: false
```

编辑 `main.py`：

```python
from __future__ import annotations

from typing import Any

from agentic_runtime.sdk import AgentContext


async def run(ctx: AgentContext, **kwargs: Any) -> dict[str, Any]:
    target = str(kwargs.get("target") or "desk").strip()
    steps: list[dict[str, Any]] = []

    state = await ctx.kernel.skill.call("robot.get_state", {}, timeout_s=5)
    steps.append(_step("robot_state", "robot.get_state", state))
    if not state.success:
        return _result(False, state.error_code or "ROBOT_STATE_UNAVAILABLE", "robot state unavailable", steps)

    photo = await ctx.kernel.skill.call(
        "perception.capture_photo",
        {"target": target, "label": f"{target}_inspection", "timeout_s": 10},
        timeout_s=15,
    )
    steps.append(_step("capture_photo", "perception.capture_photo", photo))
    if not photo.success:
        return _result(False, photo.error_code or "CAPTURE_UNAVAILABLE", "photo capture unavailable", steps)

    report = await ctx.kernel.skill.call("report.say", {"message": f"{target} inspection photo captured."}, timeout_s=5)
    steps.append(_step("report", "report.say", report))
    return _result(bool(report.success), report.error_code or "", "", steps)


def _step(name: str, skill: str, result: Any) -> dict[str, Any]:
    return {
        "name": name,
        "skill": skill,
        "success": bool(getattr(result, "success", False)),
        "error_code": str(getattr(result, "error_code", "") or ""),
        "syscall_id": str(getattr(result, "syscall_id", "") or ""),
        "audit_id": str(getattr(result, "audit_id", "") or ""),
    }


def _result(success: bool, error_code: str, reason: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "success": success,
        "error_code": error_code,
        "reason": reason,
        "steps": steps,
        "syscall_ids": [step["syscall_id"] for step in steps if step.get("syscall_id")],
        "audit_ids": [step["audit_id"] for step in steps if step.get("audit_id")],
    }
```

这个小 App 没有 manipulation，所以 `allow_manipulation: false`。这就是从风险出发写 manifest。

## 24. 必须写哪些测试？

`color_block_grasper_agent/tests` 展示了几类重要测试。

### 23.1 manifest 测试

`test_manifest.py` 检查：

```text
app 名字正确
entrypoint 是 main:run
权限包含颜色检测、对中、验证、抓取、放置、human.ask、report.say
required_capabilities 包含真实 bridge contracts
safety_policy.allow_manipulation 是 true
llm_planning_enabled 是 true
```

意义：防止代码需要某个能力，但 manifest 忘了声明。

### 23.2 边界测试

`test_kernel_boundary.py` 检查：

```text
main.py 使用 AgentContext
main.py 使用 ctx.llm.chat_json
main.py 使用 ctx.kernel.skill.call
main.py 没有 rclpy、nav2、moveit、sensor_msgs 等 forbidden imports
main.py 没有关键词解析捷径
```

意义：防止 App 变成普通 ROS2 节点，绕过 Runtime。

### 23.3 依赖缺失测试

`test_capability_unavailable.py` 模拟：

```text
LLM facade 不可用
LLM plan 非法
真实 skill backend 不可用
held verification 失败
```

意义：真实机器人系统里，缺相机、缺机械臂、缺 provider 都很常见。App 必须返回稳定错误，而不是崩溃或假成功。

### 23.4 静态边界检查

脚本：

```bash
python scripts/check_agentic_app_boundaries.py agentic_apps
```

会拒绝 Agent App 中出现：

```text
rclpy
nav2
moveit
geometry_msgs
sensor_msgs
std_msgs
/cmd_vel
/scan
/odom
/tf
OpenAICompatibleChatClient
AGENTIC_LLM_API_KEY
```

## 25. 常用开发命令

在仓库根目录运行：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
```

检查是否从模板派生：

```bash
python scripts/check_agentic_app_uses_template.py agentic_apps/color_block_grasper_agent
```

检查 Agent App 边界：

```bash
python scripts/check_agentic_app_boundaries.py agentic_apps
```

运行本 App 测试：

```bash
PYTHONPATH=agentic_runtime_src pytest -q agentic_apps/color_block_grasper_agent/tests
```

运行教程相关验收：

```bash
scripts/verify_agentic_app_tutorials.sh
```

如果你修改的是 Runtime：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src
PYTHONPATH=. pytest -q
```

如果你修改 ROS2 bridge 包：

```bash
source /opt/ros/humble/setup.bash
cd /home/ubuntu/Agentic_OS_ROS_publish
colcon build --symlink-install --base-paths ros2_bridge_src
```

注意：Agent App 开发一般不需要改 ROS2 bridge。只有新增底层真实能力时才会去 bridge 层。

## 26. 真实机器人运行前的依赖

`color_block_grasper_agent` 的真实运行需要：

```text
Runtime LLM provider 已配置
perception.center_color_block bridge 可用
perception.detect_color_block bridge 可用
perception.capture_photo bridge 可用
perception.verify_held_color_block bridge 可用
arm.get_state bridge 可用
arm.move_named bridge 可用
manipulation.pick_color_block bridge 可用
manipulation.place_color_block bridge 可用
human.ask 可用
report.say 可用
```

真实验收命令形状：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish

AGENTIC_VERIFY_REAL_COLOR_BLOCK_GRASPER=1 \
AGENTIC_VERIFY_REAL_ROS2=1 \
AGENTIC_REAL_ROBOT_ALLOW_MANIPULATION=1 \
AGENTIC_LLM_ENABLED=1 \
AGENTIC_LLM_REQUIRE=1 \
PYTHONPATH=agentic_runtime_src \
pytest -q agentic_apps/color_block_grasper_agent/tests
```

如果依赖没配好，应报告：

```text
UNVERIFIED_REAL_DEPENDENCY
missing: AGENTIC_LLM_ENABLED=1, AGENTIC_LLM_REQUIRE=1, perception.center_color_block, perception.detect_color_block, perception.verify_held_color_block, manipulation.pick_color_block, manipulation.place_color_block
next_action: configure the Runtime LLM provider and real Agentic bridge contracts, then rerun real-e2e
```

这不是失败得不好，而是安全系统正常工作：没有真实依赖，就不允许伪造成功。

## 27. 开发时最常见的错误

### 错误 1：在 App 里 import ROS2

错误想法：

```python
import rclpy
```

正确做法：

```python
await ctx.kernel.skill.call("perception.detect_color_block", args)
```

### 错误 2：让 LLM 决定底层动作

错误想法：

```text
LLM 输出 servo pulse，然后 App 发布给机械臂。
```

正确做法：

```text
LLM 只输出 target_color、place_target、steps、risk_class。
机械臂运动由 Runtime skill 和 bridge 执行。
```

### 错误 3：动作 success 就直接宣布成功

错误想法：

```text
pick action success=true -> 抓取成功
```

正确做法：

```text
pick action success=true -> 候选证据
post-pick verification verified_held=true -> 才能成功
```

### 错误 4：真实后端缺失时用 mock 通过

错误想法：

```text
如果 bridge 不存在，就返回一个假 detection。
```

正确做法：

```text
返回 COLOR_BLOCK_CAPABILITY_UNAVAILABLE 或 UNVERIFIED_REAL_DEPENDENCY。
```

### 错误 5：忘记写 `next_action`

错误结果：

```json
{"success": false, "error_code": "FAILED"}
```

正确结果：

```json
{
  "success": false,
  "error_code": "MANIPULATION_BACKEND_UNAVAILABLE",
  "reason": "arm.get_state did not verify the arm and gripper backend",
  "missing": ["arm.get_state", "gripper readiness"],
  "next_action": "Start the Agentic manipulation bridge and confirm arm and gripper readiness."
}
```

## 28. 本科生作业：仿照本例写一个简单 App

目标：写一个 `photo_report_agent`，只拍照并报告，不移动机械臂。

要求：

```text
1. 必须从 app_template 创建。
2. app.yaml 不允许 manipulation。
3. main.py 只能调用 robot.get_state、perception.capture_photo、report.say。
4. 缺相机时返回 CAPTURE_UNAVAILABLE。
5. 返回结果包含 steps、syscall_ids、audit_ids。
6. 通过 check_agentic_app_boundaries.py。
```

思考题：

1. 如果 App 只拍照，需要人工确认吗？
2. 如果 App 要移动机械臂到拍照姿态，需要新增哪些权限？
3. 如果相机 bridge 不存在，为什么不能返回一张固定图片？
4. 为什么 `report.say` 也应该通过 Runtime skill，而不是 `print()`？

## 29. 读代码路线

建议按这个顺序读：

```text
1. agentic_apps/color_block_grasper_agent/README.md
2. agentic_apps/color_block_grasper_agent/app.yaml
3. agentic_apps/color_block_grasper_agent/workflows/default.yaml
4. agentic_apps/color_block_grasper_agent/main.py 顶部常量和 run()
5. main.py 的 _plan_with_system_llm() 与 _validate_plan()
6. main.py 的 _validate_policy()
7. main.py 的 _call_skill()
8. main.py 的 _post_pick_verify()
9. main.py 的 _finish_success() 和 _finish_failure()
10. agentic_apps/color_block_grasper_agent/tests/
```

不要一开始就读 ROS2 bridge。先理解 App 的职责边界，再往下看 bridge 如何实现真实能力。

## 30. 最后一张心智图

把整个 App 记成一句话：

```text
Agentic App = 受权限约束的任务编排器
```

用本例展开：

```text
用户说“夹红色颜色块”
  -> App 让 Runtime LLM 生成 JSON plan
  -> App 校验 plan 字段、颜色、风险、固定步骤
  -> App 校验 manifest 权限和人工确认要求
  -> App 通过 Runtime skill 请求真实感知/机械臂/夹爪能力
  -> Runtime 做权限、资源锁、安全 guard、审计
  -> ROS2 bridge 接触相机、机械臂、夹爪
  -> App 不相信单次运动成功，要求 post-pick 视觉验证
  -> App 写 memory/storage/report
  -> App 返回结构化 success 或 error_code
```

如果你写的新 App 满足下面清单，就基本符合本项目的 Agentic App 设计：

```text
[ ] 从 agentic_apps/app_template 创建
[ ] app.yaml 声明了 entrypoint、permissions、required_capabilities、safety_policy、runtime_limits
[ ] main.py 入口是 async def run(ctx: AgentContext, **kwargs)
[ ] 没有 import rclpy、Nav2、MoveIt、ROS2 message 包或硬件 SDK
[ ] 没有发布 /cmd_vel，也没有订阅 /scan、/odom、/tf
[ ] 自然语言规划只用 ctx.llm.chat_json
[ ] LLM 输出必须经过确定性 JSON schema/policy 校验
[ ] 危险动作必须经过 Runtime skill 或高层 SDK
[ ] 真实动作成功后还有独立验证
[ ] 失败返回稳定 error_code、reason、missing、next_action
[ ] 结果包含 steps、syscall_ids、audit_ids
[ ] 写了 manifest、边界和失败路径测试
[ ] 跑过 check_agentic_app_uses_template.py
[ ] 跑过 check_agentic_app_boundaries.py
[ ] 跑过 pytest
```

这就是从第一性原理开发 Agentic App 的完整路线。
