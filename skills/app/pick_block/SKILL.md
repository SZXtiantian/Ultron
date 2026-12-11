# 按颜色抓取木块 App

闭环转移使用 `await apps.run("pick_block", color="red", mode="transfer", destination_m=[x,y,z])`。目标须是已知的基座坐标系桌面放置点，z 是放置后点云簇的中心高度。App 跟踪唯一同色目标在抬升、水平移动、释放和撤离后的三维位置。验收条件格式为 `placed:red@0.24000,-0.03500,0.05060`，三个坐标均保留五位小数。仅在新观测确认物体仍在原位后局部重试。inspect_transfer 使用相同参数进行只读检查。坐标、物体颜色或目标表面无法绑定时需澄清；该 App 没有任意餐具识别器。以下说明适用于旧模式。

抓取业务只在本 App 内实现：颜色阈值、点云聚类、唯一目标选择、抓取点/高度、动作顺序、任务状态、恢复与高度调整。SDK 只提供通用点云、模型、反馈、运动学、机械臂和夹爪控制；没有木块检测或抓取步骤 SDK。

调用 `await apps.run("pick_block", color="red")`；color 为 red/green/blue/yellow。默认 mode="execute"，只在开头采集一次 RGB 照片和一次彩色深度点云完成三维定位，之后执行张开→目标正上方→下降→闭合并结束，不自动抬升或末尾拍照。两类初始传感器数据是分别采集的，不声称同一次曝光。实际动作，遵守 Kernel 的运动许可和逐次确认策略。只处理工作区内唯一的同色木块，不导航、不放置、无碰撞规划，不宣称已经通过实机抓取验收。缺少颜色、有多个同色目标时要求澄清。

可选参数：mode、plan_id、step、downward_m。
- mode="plan"：拍照和点云感知，计算抓取几何，调用 plan_arm_move 预检查接近和下降两个目标，保存 App 计划；不执行机械臂/夹爪动作。
- mode="execute"：新建计划，按 open/pregrasp/descend/close 执行，闭合后结束；已张开夹爪可跳过 open。不能携带旧 plan_id。
- mode="status"：读取显式给出的 App plan_id。
- mode="step"：显式给出 App plan_id 和下一 step，仅执行这一动作；步骤不可跳跃、重复。用于用户明确要求逐步执行。
- mode="recover"：用户明确要求时，使用已知 App plan_id，恢复该计划记录的观察关节姿态，不改变夹爪。仍受 Kernel 故障锁、关节范围和工作范围限制，不自动分段。
- mode="refine_height"：已下降、下一步为 close 的有效计划，操作者指定 0<downward_m<=0.02 米，总抓取深度最多 0.04 米；只重新计算下降高度，之后仍需 mode=step 明确执行。不得自行估计额外下降量。

App plan_id 与 SDK 的机械臂 plan_id 不同，不能混用。App 状态在 var/data/apps/pick_block，10 分钟有效；SDK 单次机械臂计划 30 秒有效，只在当前 Kernel。历史 ID 不能猜测。提交动作后的失败、中断或拒绝留下 fault/pending 状态，不自动续跑、重试、松开或回位；感知/规划的发送前拒绝不会发送动作。

App 后续只检查关节反馈和初始定位时效，不再采集图像或点云。假设木块在首次定位后保持不动，不提供目标运动跟踪。初始定位默认 120 秒有效；过期停止，要求用户重新提交任务，不自动补拍。App 状态可保存 10 分钟供查询或显式恢复，但不延长定位时效。


可选用户配置在 config/apps/pick_block.toml，只写需要覆盖的项；默认设置及类型/范围声明在 App 的 app.toml 的 [config] 和 [config_schema] 中。配置由执行层加载与校验，不属于 apps.run 的任务参数，也不出现在模型的 App 能力目录里。可用 agentic app config pick_block 查看最终值及来源。手眼标定、舵机映射、关节限位属于 ros.robot 硬件配置，不放进业务逻辑。

张开夹爪之前必须完成两个目标的 SDK 规划预检查。preflight 保存的是从初始实测姿态出发的目标检查记录，不是整条抓取轨迹的安全证明，不能直接用其中 ID 执行下降。各阶段执行前从最新反馈重新建立单次计划；不改变目标，不是失败重试。没有路径、碰撞或速度/加速度规划；末端接近/下降不保证沿直线。

结果 grip_sequence_completed 只表示动作序列完成。grasp_verified=false 表示没有独立确认物体被夹起；需操作者验收。模拟结果不是实机结果。照片路径不表示模型已看到图片。
