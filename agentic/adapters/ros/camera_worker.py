"""Executed by the ROS Python interpreter; imports no client or kernel code."""
import json
from pathlib import Path
import sys
import time
import uuid


def capture(payload):
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image
    from cv_bridge import CvBridge
    import cv2

    timeout = payload["timeout"]
    rclpy.init()
    node = rclpy.create_node("agentic_camera_"+uuid.uuid4().hex[:12])
    selected = []
    started_at = time.time()
    def receive(message):
        stamp = message.header.stamp.sec + message.header.stamp.nanosec / 1e9
        age = time.time() - stamp
        if not selected and 0 < stamp and -0.5 <= age <= payload["max_age"] and message.width and message.height:
            selected.append(message)
    subscription = node.create_subscription(Image, payload["rgb_topic"], receive, qos_profile_sensor_data)
    try:
        deadline = time.monotonic() + timeout
        while not selected and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.1)
        if not selected:
            return {"ok": False, "error": {"code": "camera_timeout", "message": "No fresh RGB frame received from the configured ROS topic"}}
        message = selected[0]
        image = CvBridge().imgmsg_to_cv2(message, desired_encoding="bgr8")
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise ValueError("Image encoding failed")
        directory = Path(payload["directory"])
        image_path, metadata_path = directory / "image.jpg", directory / "metadata.json"
        stamp = message.header.stamp.sec + message.header.stamp.nanosec / 1e9
        result = {"artifact_id": payload["artifact_id"], "image_path": str(image_path),
                  "metadata_path": str(metadata_path), "simulated": False, "image_available": True,
                  "width": message.width, "height": message.height, "frame_id": message.header.frame_id,
                  "topic": payload["rgb_topic"], "acquired_at": stamp, "requested_at": started_at,
                  "received_age_s": round(time.time() - stamp, 4), "encoding": "jpeg"}
        with image_path.open("xb") as stream:
            stream.write(encoded.tobytes())
        metadata_path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        return {"ok": True, "result": result}
    finally:
        node.destroy_node()
        rclpy.shutdown()


def main():
    try:
        payload = json.load(sys.stdin)
        result = capture(payload)
    except ImportError:
        result = {"ok": False, "error": {"code": "camera_dependencies", "message": "ROS camera needs sensor_msgs, cv_bridge and OpenCV in the configured ROS environment"}}
    except Exception:
        result = {"ok": False, "error": {"code": "camera_capture", "message": "ROS camera capture failed"}}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
