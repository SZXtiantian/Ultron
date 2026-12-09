# Robot SDK

所有领域方法通过 Kernel 的契约校验、许可、调度与记录。实际可用接口以当前 `agentic sdk list` 为准；SDK 包含的方法不一定由所选后端登记。

| 接口 | 用途 | 效果 |
| --- | --- | --- |
| [sdk.robot.status](status.md) | 节点发现/模拟状态 | `read` |
| [sdk.robot.snapshot](snapshot.md) | RGB 图像采集 | `artifact` |
| [sdk.robot.move](move.md) | 模拟底盘位移，ROS 未接入 | `motion` |
| [sdk.robot.plan_relative_move](plan_relative_move.md) | 基座系相对平移规划 | `plan` |
| [sdk.robot.execute_arm_plan](execute_arm_plan.md) | 执行单次机械臂计划 | `motion` |
| [sdk.robot.model](model.md) | 硬件模型与控制单位 | `read` |
| [sdk.robot.get_joint_state](get_joint_state.md) | 新鲜关节脉冲反馈 | `read` |
| [sdk.robot.set_joint_pulses](set_joint_pulses.md) | 绝对关节脉冲目标 | `motion` |
| [sdk.robot.offset_joint_pulses](offset_joint_pulses.md) | 相对脉冲增量 | `motion` |
| [sdk.robot.gripper_state](gripper_state.md) | 归一化夹爪开口 | `read` |
| [sdk.robot.set_gripper](set_gripper.md) | 夹爪开口控制 | `motion` |
| [sdk.robot.arm_pose](arm_pose.md) | 当前反馈 FK 位姿 | `read` |
| [sdk.robot.forward_kinematics](forward_kinematics.md) | 正运动学计算 | `read` |
| [sdk.robot.inverse_kinematics](inverse_kinematics.md) | 位置加俯仰 IK | `plan` |
| [sdk.robot.plan_arm_move](plan_arm_move.md) | 绝对末端目标规划 | `plan` |
| [sdk.robot.point_cloud](point_cloud.md) | XYZRGB 点云采集 | `artifact` |
| [sdk.robot.transform_points](transform_points.md) | TF 坐标变换 | `read` |

[公共调用与调度](../overview.md)
