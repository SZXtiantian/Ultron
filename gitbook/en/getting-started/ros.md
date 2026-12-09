# ROS integration

## Environment loading

Agentic does not source `~/.zshrc`, `~/.bashrc` or vendor terminal banner scripts. The ROS adapter runs a child process using `/bin/bash --noprofile --norc`, sources existing absolute `.bash` paths from `ros.setup` in order and executes ROS code with `ros.python`.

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

Paths, distribution and topics are examples and must match the actual system. `domain_id` explicitly sets `ROS_DOMAIN_ID`; a nonempty `rmw` sets `RMW_IMPLEMENTATION`. An empty `rmw` does not explicitly override an inherited middleware choice. The ROS interpreter must import `rclpy` and the vendor message packages; the client virtual environment does not provide them automatically.

## Registration and hardware support

With `enabled=false`, ROS discovery and RGB capture can still be registered. Control, point-cloud and kinematics methods require the control adapter to be enabled. That adapter targets the integrated vendor arm and servo services; it is not a universal ROS robot driver.

Verify topics, base frame, workspace, joint limits, gripper calibration and the hand-eye matrix. `point_cloud(frame="base")` requires matching calibration and fails rather than mislabeling sensor coordinates. `robot.move` is currently available only on the mock backend.

## Startup and validation

The user or system bringup owns drivers, cameras, lidar and kinematics nodes. Agentic does not manage vendor bringup lifecycle or restart the whole ROS stack per task.

Keep `allow_motion=false` while inspecting `agentic sdk list`, `agentic sdk call robot.status` and the required read-only sensors. Discovery is not a complete health check. A method in the SDK may be absent from the configured catalog. Validate limits, feedback and confirmation policy separately before enabling motion.
