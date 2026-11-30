# sdk.robot.plan_relative_move

`await sdk.robot.plan_relative_move(dx_m=0, dy_m=0, dz_m=0, duration_s=3.0, frame="base")`。只规划基座坐标系相对平移，单位米，向量长度大于 0 且最多 0.05 米；duration_s 为 1–10 秒，frame 当前只支持 base。+Z 为向上，不是相机画面方向。“稍微”等模糊位移必须询问数值。

真实后端保持腕关节、完整姿态误差最多 3 度、位置预测误差最多 3 毫米。返回 kind="relative" 的通用机械臂计划，字段类似 plan_arm_move，另有真实后端的 orientation_error_deg 等。计划只在当前 Kernel 有效，30 秒失效、只能执行一次，不自动重建或跨重启恢复。

## 调用

```python
def plan_relative_move(dx_m: float = 0.0, dy_m: float = 0.0, dz_m: float = 0.0, duration_s: float = 3.0, frame: str = 'base') -> Call[ArmPlan]:
    ...
```

效果：规划/计算，不发送动作。

默认调用期限：25 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `dx_m` | `number` | 0.0 | minimum=-0.05; maximum=0.05 |
| `dy_m` | `number` | 0.0 | minimum=-0.05; maximum=0.05 |
| `dz_m` | `number` | 0.0 | minimum=-0.05; maximum=0.05 |
| `duration_s` | `number` | 3.0 | minimum=1; maximum=10 |
| `frame` | `string` | "base" | enum=["base"] |

## Returns

`ArmPlan`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `simulated` | `false / true` | simulated=false, simulated=true | — |
| `id` | `string` | simulated=false, simulated=true | pattern="^[0-9a-f]{32}$" |
| `created_at` | `number` | simulated=false, simulated=true | — |
| `expires_at` | `number` | simulated=false, simulated=true | — |
| `valid_for_s` | `number` | simulated=false, simulated=true | — |
| `start_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `target_position_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `delta_m` | `array[number]` | simulated=false, simulated=true | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `frame_id` | `string` | simulated=false, simulated=true | — |
| `duration_s` | `number` | simulated=false, simulated=true | minimum=1; maximum=10 |
| `gripper_preserved` | `boolean` | simulated=false, simulated=true | — |
| `collision_checked` | `boolean` | simulated=false, simulated=true | — |
| `execution_mode` | `"target_duration"` | simulated=false, simulated=true | — |
| `interpolation` | `"controller"` | simulated=false, simulated=true | — |
| `checked_constraints` | `object` | simulated=false, simulated=true | — |
| `predicted_position_m` | `array[number]` | simulated=false | minItems=3; maxItems=3; description="XYZ in metres, in frame_id" |
| `orientation_error_deg` | `number` | simulated=false | minimum=0; maximum=3 |
| `position_tolerance_m` | `number` | simulated=false | — |
| `orientation_tolerance_deg` | `number` | simulated=false | — |
| `initial_pulses` | `object` | simulated=false | — |
| `pulses` | `object` | simulated=false | — |
| `kind` | `string` | 可选 | — |
| `pitch_deg` | `number` | 可选 | minimum=-90; maximum=90 |
| `pitch_error_deg` | `number` | 可选 | minimum=0; maximum=3 |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

示例坐标、关节和目标仅演示接口，不是实机动作许可；必须使用实际模型、反馈和明确目标。

```python
async def main(sdk, apps):
    return await sdk.robot.plan_relative_move(dz_m=0.02, duration_s=3.0)
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `ik_tolerance`, `ik_unreachable`, `motion_fault`, `plan_limit`, `pose_disagreement`, `result_contract`, `timeout`, `unknown_capability`, `workspace`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)
