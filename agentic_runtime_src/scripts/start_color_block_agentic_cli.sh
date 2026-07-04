#!/usr/bin/env bash
set -euo pipefail

export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export BRIDGE_PROFILE_FILE="${BRIDGE_PROFILE_FILE:-/opt/agentic/etc/bridge_profiles/rosorin_arm_camera.yaml}"
export need_compile="${need_compile:-False}"
export MACHINE_TYPE="${MACHINE_TYPE:-ROSOrin_Mecanum_Pro}"
export DEPTH_CAMERA_TYPE="${DEPTH_CAMERA_TYPE:-aurora}"
DEPTH_CAMERA_LOG="${DEPTH_CAMERA_LOG:-/tmp/agentic_depth_camera.log}"
KINEMATICS_LOG="${KINEMATICS_LOG:-/tmp/agentic_kinematics.log}"
ROS_ROBOT_CONTROLLER_LOG="${ROS_ROBOT_CONTROLLER_LOG:-/tmp/agentic_ros_robot_controller.log}"
SERVO_CONTROLLER_LOG="${SERVO_CONTROLLER_LOG:-/tmp/agentic_servo_controller.log}"

set +u
if [ -f /opt/ros/humble/setup.bash ]; then
  source /opt/ros/humble/setup.bash
fi
if [ -f /home/ubuntu/ros2_ws/install/setup.bash ]; then
  source /home/ubuntu/ros2_ws/install/setup.bash
fi
if [ -f /home/ubuntu/agentic_ws/install/ros2_bridge/setup.bash ]; then
  source /home/ubuntu/agentic_ws/install/ros2_bridge/setup.bash
fi
source /home/ubuntu/Agentic_OS_ROS_publish/setup.bash
set -u

ros_node_ready() {
  ros2 node list --no-daemon --spin-time 3 2>/dev/null | grep -qx "$1"
}

wait_for_ros_node() {
  local node="$1"
  local timeout_s="${2:-20}"
  local deadline=$((SECONDS + timeout_s))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if ros_node_ready "$node"; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

wait_for_servo_subscriber() {
  local timeout_s="${1:-20}"
  local deadline=$((SECONDS + timeout_s))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if ros2 topic info --no-daemon --spin-time 3 /servo_controller 2>/dev/null | grep -Eq 'Subscription count: [1-9]'; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

topic_has_publisher() {
  local topic="$1"
  ros2 topic info --no-daemon --spin-time 3 "$topic" 2>/dev/null | grep -Eq 'Publisher count: [1-9]'
}

wait_for_topic_publisher() {
  local topic="$1"
  local timeout_s="${2:-25}"
  local deadline=$((SECONDS + timeout_s))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if topic_has_publisher "$topic"; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

start_depth_camera() {
  if topic_has_publisher /depth_cam/rgb0/image_raw || topic_has_publisher /camera/color/image_raw; then
    return 0
  fi
  setsid -f bash -lc \
    'source /opt/ros/humble/setup.bash; source /home/ubuntu/ros2_ws/install/setup.bash; export need_compile="${need_compile:-False}" MACHINE_TYPE="${MACHINE_TYPE:-ROSOrin_Mecanum_Pro}" DEPTH_CAMERA_TYPE="${DEPTH_CAMERA_TYPE:-aurora}"; exec ros2 launch peripherals depth_camera.launch.py' \
    >"$DEPTH_CAMERA_LOG" 2>&1
  wait_for_topic_publisher /depth_cam/rgb0/image_raw 35 || wait_for_topic_publisher /camera/color/image_raw 5
}

ros_service_ready() {
  local service="$1"
  ros2 service list --no-daemon --spin-time 3 2>/dev/null | grep -qx "$service"
}

wait_for_ros_service() {
  local service="$1"
  local timeout_s="${2:-25}"
  local deadline=$((SECONDS + timeout_s))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if ros_service_ready "$service"; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

start_kinematics() {
  if ros_service_ready /kinematics/get_current_pose && ros_service_ready /kinematics/set_pose_target; then
    return 0
  fi
  setsid -f bash -lc \
    'source /opt/ros/humble/setup.bash; source /home/ubuntu/ros2_ws/install/setup.bash; export need_compile="${need_compile:-False}" MACHINE_TYPE="${MACHINE_TYPE:-ROSOrin_Mecanum_Pro}"; exec ros2 launch kinematics kinematics_node.launch.py' \
    >"$KINEMATICS_LOG" 2>&1
  wait_for_ros_service /kinematics/get_current_pose 35 && wait_for_ros_service /kinematics/set_pose_target 10
}

start_ros_robot_controller() {
  if ros_node_ready /ros_robot_controller; then
    return 0
  fi
  setsid -f bash -lc \
    'source /opt/ros/humble/setup.bash; source /home/ubuntu/ros2_ws/install/setup.bash; export need_compile="${need_compile:-False}" MACHINE_TYPE="${MACHINE_TYPE:-ROSOrin_Mecanum_Pro}"; exec ros2 launch ros_robot_controller ros_robot_controller.launch.py' \
    >"$ROS_ROBOT_CONTROLLER_LOG" 2>&1
  wait_for_ros_node /ros_robot_controller 25
}

start_servo_controller() {
  if ros_node_ready /controller_manager; then
    return 0
  fi
  setsid -f bash -lc \
    'source /opt/ros/humble/setup.bash; source /home/ubuntu/ros2_ws/install/setup.bash; export need_compile="${need_compile:-False}" MACHINE_TYPE="${MACHINE_TYPE:-ROSOrin_Mecanum_Pro}"; exec ros2 launch servo_controller servo_controller.launch.py' \
    >"$SERVO_CONTROLLER_LOG" 2>&1
  wait_for_ros_node /controller_manager 25
}

start_depth_camera || {
  echo "深度相机未就绪，日志: $DEPTH_CAMERA_LOG" >&2
}
start_kinematics || {
  echo "kinematics 未就绪，日志: $KINEMATICS_LOG" >&2
}
start_ros_robot_controller || {
  echo "ros_robot_controller 未就绪，日志: $ROS_ROBOT_CONTROLLER_LOG" >&2
}
start_servo_controller || {
  echo "servo_controller 未就绪，日志: $SERVO_CONTROLLER_LOG" >&2
}
wait_for_servo_subscriber 15 || {
  echo "/servo_controller 尚未出现底层订阅者，日志: $SERVO_CONTROLLER_LOG" >&2
}

exec python -m agentic_runtime.nl_gateway --real --allow-arm-motion --yes "$@"
