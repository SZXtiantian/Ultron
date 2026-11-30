# 权限、执行边界与审计

## 运动许可

```toml
[robot]
backend = "ros"
allow_motion = false
require_motion_confirmation = true
```

`allow_motion=false` 拒绝运动能力调用。设为 true 后，`require_motion_confirmation=true` 要求每次运动由操作者确认；设为 false 时按用户配置免确认并记录 `auto_approved`。客户端模型和脚本不能自行批准，也不能修改这些设置。

确认最多等待 120 秒；任务总期限可能更早到达。确认发生在获取执行资源之前，后端执行前还会复核状态。模拟能力是否标记为运动以实际目录的 `motion` 为准。

## 计划与反馈

机械臂计划检查已配置的关节范围、起终点工作区、运动学与参考反馈。计划不包含完整路径、碰撞或速度/加速度检查。`duration_s` 交给控制器插补，不能理解为峰值速度限制；没有固定 150 pulse 的单步增量限制，也不会自动将目标拆成多次命令。

SDK 计划只在当前 Kernel 中有效，30 秒过期、只能执行一次。执行前检查反馈变化和其他控制器/发布者冲突。失败不自动恢复、重试或松开夹爪。

## 状态的含义

- `simulated=true`：合成数据，不能当作硬件验收。
- `command_completed`：命令处理完成，不等于任务目标达成。
- `target_reached`：反馈是否到达指定目标，不等于物体被抓住。
- `collision_checked=false`：没有做碰撞检查，不是检查后发现无碰撞。
- FK/IK 的位置是计算值，关节反馈不等于独立测得的末端位姿。

取消 Python 调用或停止 Kernel 不保证撤回已发送的硬件命令。设备可能仍在运动；当前没有实现通用急停或自动恢复。传输超时可能返回 `command_may_have_been_sent=true`，此时先检查实际状态，不能自动重试。

## 审计

Kernel 事件日志记录调用生命周期；完整结果和错误保存在任务目录。见[执行记录](../reference/records.md)。记录与进程隔离有助于排查，不构成完整安全认证或不可信代码沙箱。
