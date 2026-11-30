# 按颜色抓取木块

## 流程

`pick_block` 支持 red、green、blue、yellow。先读取硬件模型，采集一张 RGB 图像和一次 XYZRGB 点云，通过 App 的颜色阈值、聚类和唯一目标选择定位。RGB 与点云分别采集，不保证同一曝光。

根据表面位置计算上方接近点和下降点，预检查两个目标后才张开夹爪；随后按 open → pregrasp → descend → close 执行。夹爪本来已张开时跳过 open。过程中不重复拍照或采集点云，但读取反馈，并在各次动作前重新建立单次 SDK 计划。

目标必须在初始定位后保持不动。默认定位时效 120 秒；过期停止，不自动补拍。两个初始目标的预检查不是完整轨迹或碰撞安全证明。

## Parameters

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `color` | required | red / green / blue / yellow |
| `mode` | execute | plan / execute / status / step / recover / refine_height |
| `plan_id` | None | 已保存的 App 计划 ID，不能替代 SDK 计划 ID |
| `step` | None | step 模式明确执行的下一步骤 |
| `downward_m` | None | refine_height 的额外下降米数 |

## 模式

| 模式 | 行为 | 实际动作 |
| --- | --- | --- |
| plan | 感知、定位、两个目标预检查、保存 App 计划 | 无 |
| execute | 新建计划并执行完整开合/接近/下降流程 | 有 |
| status | 读取显式 App plan_id 的状态 | 无 |
| step | 只执行计划的下一指定动作，不能跳步或重复 | 有 |
| recover | 显式恢复计划记录的观察关节姿态，夹爪不变 | 有 |
| refine_height | 已下降且下步为 close 时，调整下降目标并插入待执行 descend | 无；之后 step 才动作 |

额外下降要求 `0 < downward_m <= 0.02`，累计抓取深度不超过 0.04 米。不得凭“降一点”自行猜测数值。

## 状态和返回

App 状态位于 `var/data/apps/pick_block/<id>.json`，计划最多 10 分钟可加载，但不延长初始定位时效。动作前记录 pending，失败记录 fault；不自动继续、回位或松开。SDK 单次机械臂计划另有 30 秒期限，只能使用一次。

完成结果的 `status="grip_sequence_completed"` 表示闭合序列结束。`lifted=false`、`placed=false`、`grasp_verified=false` 分别说明没有抬升、放置和独立抓取验证。不能凭这个结果宣称物体已经被夹起。

```python
async def main(sdk, apps):
    return await apps.run("pick_block", color="red", mode="plan")
```

默认参数和覆盖方式见 [App Manifest](app-manifest.md)。
