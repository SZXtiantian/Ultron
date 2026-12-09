# Robot SDK

Domain methods pass through Kernel contracts, permissions, scheduling and recording. Availability comes from `agentic sdk list`; not every SDK method is registered by every backend.

| Method | Purpose | Effect |
| --- | --- | --- |
| [sdk.robot.status](status.md) | Discover ROS nodes or read synthetic robot state; not a hardware health guarantee | `read` |
| [sdk.robot.snapshot](snapshot.md) | Capture a fresh image artifact; synthetic backend does not produce an image | `artifact` |
| [sdk.robot.move](move.md) | Base displacement (currently synthetic backend only) | `motion` |
| [sdk.robot.plan_relative_move](plan_relative_move.md) | Plan a <=5 cm base-frame end-effector translation; no collision planning | `plan` |
| [sdk.robot.execute_arm_plan](execute_arm_plan.md) | Execute a fresh single-use absolute or relative arm plan; preserve gripper | `motion` |
| [sdk.robot.model](model.md) | Read configured robot limits and control units; not device health | `read` |
| [sdk.robot.get_joint_state](get_joint_state.md) | Read fresh physical joint pulse feedback | `read` |
| [sdk.robot.set_joint_pulses](set_joint_pulses.md) | Set explicitly specified hardware servo pulse targets | `motion` |
| [sdk.robot.offset_joint_pulses](offset_joint_pulses.md) | Read fresh feedback and apply one pulse increment under one resource lease | `motion` |
| [sdk.robot.gripper_state](gripper_state.md) | Read normalized gripper opening; not force or object detection | `read` |
| [sdk.robot.set_gripper](set_gripper.md) | Set normalized opening (1=open, 0=closed); return contact/target evidence without grasp inference | `motion` |
| [sdk.robot.arm_pose](arm_pose.md) | Compute current endpoint pose from fresh physical joint feedback and FK | `read` |
| [sdk.robot.forward_kinematics](forward_kinematics.md) | Calculate FK for explicit arm joint pulses; no actuator command | `read` |
| [sdk.robot.inverse_kinematics](inverse_kinematics.md) | Calculate and FK-check a pitch-constrained IK solution; not a motion plan | `plan` |
| [sdk.robot.plan_arm_move](plan_arm_move.md) | Prepare a single-use absolute endpoint plan in the configured base frame | `plan` |
| [sdk.robot.point_cloud](point_cloud.md) | Capture a fresh XYZRGB binary artifact in sensor or calibrated base coordinates; no object recognition | `artifact` |
| [sdk.robot.transform_points](transform_points.md) | Transform up to 256 positions between available TF frames; no detection | `read` |

[Common calls and scheduling](../overview.md)
