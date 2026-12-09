# Robot SDK 的逐接口资源策略

资源定义来自 `agentic/kernel/services/robot_resources.py`，绑定到可信 Capability。公开 SDK 名称、输入与结果契约不变。S 为 shared 稳态读取，X 为 exclusive 独占控制，C1 为容量固定 1 的后端通道。

## 物理状态与后端通道分开

| 资源 | 含义 | 策略 |
| --- | --- | --- |
| robot.arm | 机械臂状态与控制 | 读取 S，控制 X |
| robot.gripper | 夹爪状态与控制 | 读取 S，控制 X |
| robot.base | 基座稳定性 | 感知、规划与机械臂/夹爪控制取得 S；底盘控制须取得 X |
| robot.camera | 相机数据源 | 当前只有读取 S；App 阶段可显式预留 X |
| ros.servo_bus | 厂商舵机反馈/命令通道 | C1，不能通过配置增大 |
| ros.kinematics | 厂商 FK 与运动学模型服务 | C1，不能通过配置增大 |
| ros.tf | TF 数据读取 | S |

读取共享只允许读取者相互并行，不允许与控制并行。相机采集仍持有 arm/gripper/base 的稳态 S 锁，运动命令取得对应的 X 锁，因此不会为了提高并发而在运动过程中采集需要稳定状态的数据。相机数据从现有 ROS 话题订阅，各请求使用独立节点与产物目录，不在每次拍照时重新启动相机驱动。

设备配置容量保持 1；capacity 数值只决定 C 模式配额，不代表允许增加 X 控制者。S 模式不消耗 C 配额，最多 64 个共享租约，且继续受队列、Session、请求类型配额约束。

## 当前接口声明上限

Catalog 中 resource_claims 是该接口可能需要的最大声明，实际声明在校验参数后解析、冻结，并写入 Operation。表中的参数相关接口不会在所有调用中都取得全部上限资源。

| SDK | 声明上限 |
| --- | --- |
| `sdk.robot.status` | 无设备/通道占用 |
| `sdk.robot.snapshot` | `robot.arm` S、`robot.gripper` S、`robot.base` S、`robot.camera` S |
| `sdk.robot.plan_relative_move` | `robot.arm` S、`robot.gripper` S、`robot.base` S、`ros.servo_bus` C1、`ros.kinematics` C1 |
| `sdk.robot.execute_arm_plan` | `robot.arm` X、`robot.gripper` S、`robot.base` S、`ros.servo_bus` C1 |
| `sdk.robot.model` | 无设备/通道占用 |
| `sdk.robot.get_joint_state` | `robot.arm` S、`robot.gripper` S、`ros.servo_bus` C1 |
| `sdk.robot.set_joint_pulses` | `robot.arm` X、`robot.gripper` X、`robot.base` S、`ros.servo_bus` C1、`ros.kinematics` C1 |
| `sdk.robot.offset_joint_pulses` | `robot.arm` X、`robot.gripper` X、`robot.base` S、`ros.servo_bus` C1、`ros.kinematics` C1 |
| `sdk.robot.gripper_state` | `robot.arm` S、`robot.gripper` S、`ros.servo_bus` C1 |
| `sdk.robot.set_gripper` | `robot.arm` S、`robot.gripper` X、`robot.base` S、`ros.servo_bus` C1 |
| `sdk.robot.arm_pose` | `robot.arm` S、`robot.gripper` S、`robot.base` S、`ros.servo_bus` C1、`ros.kinematics` C1 |
| `sdk.robot.forward_kinematics` | `ros.kinematics` C1 |
| `sdk.robot.inverse_kinematics` | `robot.arm` S、`robot.gripper` S、`robot.base` S、`ros.servo_bus` C1、`ros.kinematics` C1 |
| `sdk.robot.plan_arm_move` | `robot.arm` S、`robot.gripper` S、`robot.base` S、`ros.servo_bus` C1、`ros.kinematics` C1 |
| `sdk.robot.point_cloud` | `robot.arm` S、`robot.gripper` S、`robot.base` S、`robot.camera` S、`ros.servo_bus` C1、`ros.kinematics` C1 |
| `sdk.robot.transform_points` | `robot.arm` S、`robot.gripper` S、`robot.base` S、`ros.tf` S |

`robot.move` 目前只在 mock 后端提供，占用 mock.base X；不能将它当作真实底盘或导航功能。mock 模型使用同样的状态锁语义，但不虚构 ROS 串口或运动学通道。

## 按参数解析的依赖

- `set_joint_pulses` 根据 pulses 的目标 ID 选择 arm/gripper X；另一个执行器仍取 S，因为当前后端会读取并核验全部六个舵机。`offset_joint_pulses` 同样按 joint_id 解析。
- `set_gripper` 取 gripper X、arm/base S、servo_bus C1；夹爪目标不需要 FK，因此不占运动学服务。
- `execute_arm_plan` 取 arm X、gripper/base S、servo_bus C1；执行已计算的脉冲目标，不重新计算 FK。
- `forward_kinematics` 使用显式脉冲输入，只占运动学服务，不读取物理关节或占用 arm/gripper/camera 状态。
- IK 和运动规划会读取关节并核验状态；必须取得稳态锁、反馈通道和运动学服务，不能把它们误判成完全独立于硬件状态的纯计算。
- 点云即使返回 sensor 坐标，也会读取采集前后的关节反馈。只有 base 坐标转换再取得运动学通道进行 FK。
- TF 的不同坐标系转换取得稳态状态与 TF 读取锁；同坐标系的恒等转换在本地复制数据，不启动 ROS worker，不占物理资源。

可信解析器不能超出 Catalog 公布的资源范围、访问模式或单位数。模型和脚本只能传业务参数，不能选择资源、锁模式或隔离范围。

## 阶段租约与故障

App 声明的阶段租约保持独占。SDK 可继承已预留的物理状态资源，后端通道仍按每次调用单独调度，无需把 ROS 内部通道写进 App manifest。mock 阶段也会预留对应基座，防止模拟底盘请求插入定位/控制阶段。

Operation 保存实际 resource_claims 与 uncertain_resources。后者仅列出该次命令可能改变的执行器，例如夹爪命令只标记 gripper。运动完成状态未知时，在释放租约前隔离这些执行器，不把纯计算服务或未改变的相机一起标为运动未知。其他请求若依赖这个执行器的稳态，仍会被隔离阻止，不能绕过检查继续动作。

Kernel 在运行中持久记录可能受影响的执行器集合；重启中断不自动恢复任务。后端未确认退出时，实际占用的全部资源继续隔离。诊断信息区分反馈条数异常与具体关节 position 不完整，不自动重发命令或重试反馈。

## 停止与期限

队列期限放在资源租约的准入上下文内，避免“已取得资源、取消却发生在接收结果之前”时丢失租约。Kernel 使用可保留取消的超时封装，兼容 Python 3.10 的通知/完成竞态；调用者取消时先等待子操作清理，再结束请求。后台无法确认停止时仍按隔离规则处理，停止不是硬件急停。

## 验证边界

共享读取、串口串行、FK 独立性、参数解析、阶段租约与隔离行为通过合成后端测试；可使用隔离目录进行相机、反馈、FK 与点云的只读实机验证。只读验证不等于已完成运动、碰撞、动态标定或抓取验收。Kernel 只协调自身请求，厂商或第三方 ROS 控制器不会自动遵循这些租约。

长作业 Job 生命周期、持续传感器流订阅、真实导航和 VLA 不在本阶段范围。
