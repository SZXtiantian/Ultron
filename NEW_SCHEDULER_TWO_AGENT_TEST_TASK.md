# Codex 测试任务：新调度器双 Agent 验证

## 背景

当前需要测试新的调度器是否能正确发现、选择、调度下面两个 Agentic App：

- `robot_photographer_agent`
- `lab_workstation_inspection_agent`

App 目录在：

```bash
/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps
```

本轮测试重点不是重新实现 Agent，而是验证新调度器能否在自然语言输入下正确路由、生成计划、执行或 dry-run，并输出结构化结果。

## 必须遵守的边界

- 不要修改 `/opt/ros/*`、ROS2/Nav2/MoveIt upstream 或机器人厂商驱动源码。
- Agent App 不允许 import `rclpy`。
- Agent App 不允许直接 publish `/cmd_vel`。
- Agent App 不允许直接订阅 `/scan`、`/odom`、`/tf`。
- Agent App 不允许直接调用 Nav2、MoveIt action。
- 真实机器人运动必须经过 Runtime 权限、安全检查、资源锁和审计。
- 如果测试需要真实移动底盘或机械臂，必须先确认现场安全，并明确使用 `--real`、`--allow-arm-motion`、`--yes` 或对应审批环境变量。
- 如果只是在验证新调度器逻辑，优先使用 mock/dry-run，不要启动真实物理动作。

## 需要测试的能力

### 1. App 发现

验证新调度器或 AppIndex 能发现这两个 app。

期望至少包含：

```text
robot_photographer_agent
lab_workstation_inspection_agent
```

可参考命令：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps \
python3 - <<'PY'
from agentic_runtime.dispatcher.app_index import AppIndex
idx = AppIndex.load("/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps")
for entry in idx.entries:
    print(entry.app_id, entry.dispatch_enabled, entry.intents)
PY
```

通过条件：

- `robot_photographer_agent` 存在，dispatch enabled。
- `lab_workstation_inspection_agent` 存在，dispatch enabled。
- 两者 intent 不应互相覆盖导致误选。

### 2. Manifest 和 forbidden import 检查

检查两个 app 的 manifest/config 能被解析，且没有 ROS2 违规调用。

可参考：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
python3 -m py_compile $(find agentic_apps/robot_photographer_agent agentic_apps/lab_workstation_inspection_agent -name '*.py' -not -path '*/__pycache__/*')

rg -n "import rclpy|from rclpy|/cmd_vel|/scan|/odom|/tf|NavigateToPose|MoveGroup" \
  agentic_apps/robot_photographer_agent \
  agentic_apps/lab_workstation_inspection_agent || true
```

通过条件：

- `py_compile` 成功。
- 不出现 forbidden import/direct ROS2 控制。如果出现，需要判断是否只是文档文本；代码中出现则失败。

### 3. Photographer Agent 单独路由测试

输入示例：

```text
左转5度，上抬5度拍照
右转30度，下压10度拍照
拍一张照片
```

期望：

- 选择 `robot_photographer_agent`。
- 对角度输入生成 intent `parametric_camera_capture`。
- `左转5度，上抬5度拍照` 应解析为：
  - `yaw_deg = 5`
  - `pitch_deg = 5`
- `右转30度，下压10度拍照` 应解析为：
  - `yaw_deg = -30`
  - `pitch_deg = -10`
- 越界请求如 `左转91度拍照` 必须被拒绝，错误码应类似 `CAMERA_YAW_RANGE_INVALID`。

可先直接测试 app planner：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps/robot_photographer_agent \
python3 - <<'PY'
import json
from planner import plan_task
from validation import validate_plan

for text in ["左转5度，上抬5度拍照", "右转30度，下压10度拍照", "左转91度拍照"]:
    print("INPUT:", text)
    plan = plan_task({"text": text})
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    try:
        validated = validate_plan(plan, allow_arm_motion=True, assume_yes=True)
        print("VALIDATED:", json.dumps(validated["steps"], ensure_ascii=False, indent=2))
    except Exception as exc:
        print("REJECTED:", exc.__class__.__name__, getattr(exc, "code", ""), getattr(exc, "reason", str(exc)))
PY
```

### 4. Workstation Inspection Agent 单独路由测试

输入示例：

```text
巡检1，2，3，4，5号工位
巡检7到10号工位
检查工位3
```

期望：

- 选择 `lab_workstation_inspection_agent`。
- intent 为 `lab_workstation_inspection`。
- LLM 只决定语义访问顺序，不产生底层运动指令。
- 如果 LLM 不可用，应使用配置中的 fallback 路线策略，或返回结构化 LLM 不可用错误；不能静默 mock 成成功。
- App 内最终运动仍应通过 `ctx.robot.navigate_to(place)`、`ctx.robot.inspect_area(place)`、`ctx.arm.move_named(...)` 等 Runtime 高层 API。

可先测试 app 入口导入和 skill manifest：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps \
python3 - <<'PY'
import yaml
from pathlib import Path
from lab_workstation_inspection_agent import main

skill = Path("agentic_apps/lab_workstation_inspection_agent/skills/lab_workstation.inspect.yaml")
print("main.run exists:", hasattr(main, "run"))
print(yaml.safe_load(skill.read_text(encoding="utf-8"))["name"])
PY
```

### 5. 新调度器路由测试

请先找到新调度器的实际入口。如果已有 CLI，优先使用 CLI；如果没有 CLI，用 Python 直接实例化调度器类。

需要测试以下自然语言输入：

```text
左转5度，上抬5度拍照
巡检1，2，3，4，5号工位
检查工位3
右转30度，下压10度拍照
```

每条输入需要记录：

- `selected_app_id`
- `intent`
- `risk_class`
- `requires_motion`
- `needs_confirmation`
- 计划步骤摘要
- 是否 dry-run/mock/real
- 结构化错误码，如果失败

通过条件：

- 拍照类输入路由到 `robot_photographer_agent`。
- 工位巡检类输入路由到 `lab_workstation_inspection_agent`。
- 调度器不能把 `巡检1，2，3，4，5号工位` 错路由到拍照 agent。
- 调度器不能把 `右转30度，下压10度拍照` 错路由到巡检 agent。
- 需要运动的任务必须要求确认或 operator opt-in。

如果使用现有 `nl_gateway` 做参考，命令形态类似：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps \
python3 -m agentic_runtime.nl_gateway --mock --json --dry-run --no-llm "左转5度，上抬5度拍照"
```

如果新调度器有自己的命令，请替换成新调度器入口，但保留同样的输入集和断言。

### 6. 双 Agent 组合任务测试

如果新调度器支持把一个用户请求拆成多 app 子任务，请测试：

```text
先巡检1号工位，然后左转5度上抬5度拍照
先检查工位3，再拍一张照片
```

期望：

- 生成两个子任务或 DAG 节点。
- 第一个子任务由 `lab_workstation_inspection_agent` 处理。
- 第二个子任务由 `robot_photographer_agent` 处理。
- 两个子任务之间资源锁不能冲突：
  - navigation/robot base 资源由巡检占用。
  - arm/camera 资源由拍照占用。
- 如果调度器当前不支持组合拆解，应返回结构化 `UNSUPPORTED_COMPOSITE_TASK` 或类似错误，并在测试报告里标注为当前能力缺口，不能伪装成功。

### 7. Mock/dry-run 测试

在没有真实机器人审批时，只跑 mock/dry-run：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps \
pytest -q agentic_apps/robot_photographer_agent/tests/test_plan_validation.py \
          agentic_apps/robot_photographer_agent/tests/test_aios_manifest.py \
          agentic_apps/robot_photographer_agent/tests/test_entry_loads.py
```

如果新调度器有自己的测试目录，请新增或运行对应测试，覆盖：

- app discovery
- route selection
- permission confirmation
- dry-run execution
- structured failure

### 8. 真实机器人测试，仅在明确批准后执行

真实测试前必须确认：

- 现场安全。
- 机器人周围无遮挡。
- 机械臂供电和舵机状态正常。
- ROS2 bridge、vendor controller、servo controller、camera driver 已启动。
- 用户明确允许真实动作。

真实拍照最小测试建议：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish
source /opt/ros/humble/setup.bash
source /home/ubuntu/ros2_ws/install/setup.bash
source /home/ubuntu/Agentic_OS_ROS_publish/install/setup.bash 2>/dev/null || true

PYTHONPATH=/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src:/home/ubuntu/Agentic_OS_ROS_publish/agentic_apps \
python3 -m agentic_runtime.photo_cli --real --json --allow-arm-motion --yes "右转2度，下压2度拍照"
```

真实巡检测试建议先只测一个工位：

```bash
cd /home/ubuntu/Agentic_OS_ROS_publish/agentic_apps/lab_workstation_inspection_agent
AGENTIC_REAL_ROBOT_APPROVED=1 RETURN_TO="门口" scripts/run_real_lab_inspection.sh "工位1"
```

注意：如果目标 publish runtime 尚未同步最新 ROS bridge/runtime 能力，真实拍照可能缺少 `arm.move_camera_pose`，需要先同步 runtime 和 bridge。不要在 App 内绕过 Runtime 直接发 ROS topic。

## 需要产出的测试报告

请在测试结束后写一份中文报告，建议放到：

```bash
/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src/docs/new_scheduler_two_agent_test_report.md
```

报告必须包含：

- 测试日期和机器环境。
- 使用的新调度器入口。
- 是否 mock/dry-run/real。
- 每条自然语言输入的调度结果。
- 选中的 app、intent、risk、confirmation 状态。
- 成功的命令和关键输出摘要。
- 失败项的错误码、原因、是否为代码问题或环境问题。
- 是否发现 forbidden ROS2 调用。
- 是否需要补测试、补 manifest、补 Runtime/bridge 同步。

## Done 条件

- 两个 app 均能被新调度器发现。
- 拍照类输入稳定路由到 `robot_photographer_agent`。
- 巡检类输入稳定路由到 `lab_workstation_inspection_agent`。
- 参数化角度拍照计划能正确解析 yaw/pitch，并拒绝越界。
- 巡检任务不依赖字符串硬编码顺序来执行物理动作；LLM 只做语义顺序规划，运动仍走 Runtime。
- 所有需要真实动作的任务都有权限/确认保护。
- 生成中文测试报告。
