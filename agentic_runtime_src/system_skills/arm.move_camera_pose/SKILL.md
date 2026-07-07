# arm.move_camera_pose

```json agentic-skill
{
  "access": {
    "irreversible": true,
    "required": true,
    "resource_type": "robot_motion"
  },
  "implementation": {
    "action": "/agentic/arm/move_camera_pose",
    "action_type": "agentic_msgs/action/MoveArmCameraPose",
    "bridge": "manipulation_bridge_node",
    "client_defaults": {
      "timeout_s": 8
    },
    "client_method": "move_arm_camera_pose",
    "json_output_fields": {
      "result": "result_json"
    },
    "request_id_field": "request_id",
    "ros2_backend_type": "parametric_servo_pose",
    "type": "ros2_action"
  },
  "input_schema": {
    "properties": {
      "pitch_deg": {
        "maximum": 30,
        "minimum": -30,
        "type": "number"
      },
      "timeout_s": {
        "maximum": 8,
        "minimum": 1,
        "type": "integer"
      },
      "yaw_deg": {
        "maximum": 90,
        "minimum": -90,
        "type": "number"
      }
    },
    "required": [
      "yaw_deg",
      "pitch_deg"
    ],
    "type": "object"
  },
  "name": "arm.move_camera_pose",
  "observability": {
    "audit": true,
    "record_feedback": true,
    "record_result": true
  },
  "output_schema": {
    "properties": {
      "error_code": {
        "type": "string"
      },
      "reason": {
        "type": "string"
      },
      "result": {
        "type": "object"
      },
      "success": {
        "type": "boolean"
      }
    },
    "required": [
      "success"
    ],
    "type": "object"
  },
  "permission_requirements": [
    "arm.move.camera_pose"
  ],
  "resource_requirements": {
    "locks": [
      "arm"
    ]
  },
  "retry_policy": {
    "max_attempts": 0,
    "retry_on": []
  },
  "safety_constraints": {
    "allow_cancel": true,
    "max_duration_s": 8,
    "pitch_deg_range": [
      -30,
      30
    ],
    "require_estop_released": true,
    "runtime_timeout_margin_s": 2,
    "workspace_bounds_check": true,
    "yaw_deg_range": [
      -90,
      90
    ]
  },
  "schema_version": 1,
  "scope": "system",
  "timeout_s": 8
}
```

## Purpose

Move the camera yaw/pitch pose through the AgenticOS manipulation bridge.

## Usage

Call this skill through the Agentic Runtime skill API. Agent Apps must not call ROS2, robot topics, Nav2, MoveIt, or vendor drivers directly.

## Safety

Permission checks, resource locks, safety checks, timeouts, cancellation, system call records, and audit logs are enforced by the Runtime before the implementation is invoked.
