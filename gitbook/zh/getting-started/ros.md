# ROS 接入

## 环境加载

Agentic 不加载 `~/.zshrc`、`~/.bashrc` 或厂商终端横幅脚本。ROS 适配器在独立子进程中使用 `/bin/bash --noprofile --norc`，按顺序 source `ros.setup` 中的现存绝对 `.bash` 路径，然后使用 `ros.python` 执行 ROS 工作代码。

```toml
[robot]
backend = "ros"
allow_motion = false
require_motion_confirmation = true

[ros]
setup = ["/opt/ros/humble/setup.bash", "/home/user/ros_ws/install/local_setup.bash"]
python = "/usr/bin/python3"
domain_id = 0
rmw = ""
rgb_topic = "/depth_cam/rgb0/image_raw"

[ros.robot]
enabled = false
```

路径、发行版和话题仅为示例，必须匹配实际系统。`domain_id` 会显式设置 `ROS_DOMAIN_ID`；非空 `rmw` 设置 `RMW_IMPLEMENTATION`。`rmw=""` 不显式覆盖进程环境里的实现。ROS 解释器须能导入 `rclpy` 及构建的厂商消息包，不能假定客户端虚拟环境已经具备这些依赖。

## 能力登记与硬件适配

`enabled=false` 时仍可登记 ROS 节点发现与 RGB 图像采集；控制、点云和运动学能力只有启用控制适配器后才登记。当前控制适配器面向已接入的厂商机械臂和舵机服务，不是任意 ROS 机器人的通用驱动。

配置 `ros.robot` 时还要核实话题、基座坐标、工作区、关节限位、夹爪标定和手眼矩阵。`point_cloud(frame="base")` 需要匹配的手眼标定；缺失时失败，不用传感器坐标假装基座坐标。底盘 `robot.move` 当前仅在模拟后端存在。

## 启动与测试

用户或系统 bringup 负责启动驱动、相机、雷达、运动学等底层 ROS 服务。Agentic 不自动管理厂商 bringup 的生命周期，SDK 调用也不应反复启动整套 ROS。

先保持 `allow_motion=false`，依次检查 `agentic sdk list`、`agentic sdk call robot.status` 和需要的只读传感器接口。节点发现成功不代表所有硬件健康；SDK 方法存在也不表示当前配置已登记。启用真实动作前单独核对范围、反馈和确认策略。
