"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from dataclasses import dataclass,field
from typing import Any
from agentic.sdk.types import Request,Result

@dataclass(frozen=True,kw_only=True)
class StatusRequest(Request):
    pass

@dataclass(frozen=True,kw_only=True)
class StatusResult(Result):
    backend: str
    simulated: bool
    read_only: bool | None = field(default=None,metadata={"omit_none":True})
    nodes: list[list[str]] | None = field(default=None,metadata={"omit_none":True})
    discovery_seconds: float | None = field(default=None,metadata={"omit_none":True})
    position_m: list[float] | None = field(default=None,metadata={"omit_none":True})
    step: int | None = field(default=None,metadata={"omit_none":True})
    frame_id: str | None = field(default=None,metadata={"omit_none":True})
    opening: float | None = field(default=None,metadata={"omit_none":True})
    cameras: list[str] | None = field(default=None,metadata={"omit_none":True})
    workspace_min_m: list[float] | None = field(default=None,metadata={"omit_none":True})
    workspace_max_m: list[float] | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class SnapshotRequest(Request):
    pass

@dataclass(frozen=True,kw_only=True)
class SnapshotResult(Result):
    simulated: bool
    image_available: bool
    artifact_id: str | None = field(default=None,metadata={"omit_none":True})
    image_path: str | None = field(default=None,metadata={"omit_none":True})
    metadata_path: str | None = field(default=None,metadata={"omit_none":True})
    width: int | None = field(default=None,metadata={"omit_none":True})
    height: int | None = field(default=None,metadata={"omit_none":True})
    frame_id: str | None = field(default=None,metadata={"omit_none":True})
    topic: str | None = field(default=None,metadata={"omit_none":True})
    acquired_at: float | None = field(default=None,metadata={"omit_none":True})
    requested_at: float | None = field(default=None,metadata={"omit_none":True})
    received_age_s: float | None = field(default=None,metadata={"omit_none":True})
    encoding: str | None = field(default=None,metadata={"omit_none":True})
    frame: str | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class MoveRequest(Request):
    distance_m: float

@dataclass(frozen=True,kw_only=True)
class MoveResult(Result):
    simulated: bool
    position_m: float

@dataclass(frozen=True,kw_only=True)
class PlanRelativeMoveRequest(Request):
    dx_m: float = 0.0
    dy_m: float = 0.0
    dz_m: float = 0.0
    duration_s: float = 3.0
    frame: str = 'base'

@dataclass(frozen=True,kw_only=True)
class ArmPlan(Result):
    simulated: bool
    id: str
    created_at: float
    expires_at: float
    valid_for_s: float
    start_position_m: list[float]
    target_position_m: list[float]
    delta_m: list[float]
    frame_id: str
    duration_s: float
    gripper_preserved: bool
    collision_checked: bool
    execution_mode: str
    interpolation: str
    checked_constraints: dict[str, bool]
    predicted_position_m: list[float] | None = field(default=None,metadata={"omit_none":True})
    orientation_error_deg: float | None = field(default=None,metadata={"omit_none":True})
    position_tolerance_m: float | None = field(default=None,metadata={"omit_none":True})
    orientation_tolerance_deg: float | None = field(default=None,metadata={"omit_none":True})
    initial_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    kind: str | None = field(default=None,metadata={"omit_none":True})
    pitch_deg: float | None = field(default=None,metadata={"omit_none":True})
    pitch_error_deg: float | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class ExecuteArmPlanRequest(Request):
    plan_id: str

@dataclass(frozen=True,kw_only=True)
class ExecuteArmPlanResult(Result):
    simulated: bool
    command_completed: bool
    physical_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    step: str | None = field(default=None,metadata={"omit_none":True})
    target_reached: bool | None = field(default=None,metadata={"omit_none":True})
    plan_id: str
    frame_id: str
    delta_m: list[float]
    target_position_m: list[float]
    gripper_preserved: bool
    collision_checked: bool

@dataclass(frozen=True,kw_only=True)
class ModelRequest(Request):
    pass

@dataclass(frozen=True,kw_only=True)
class ModelResult(Result):
    simulated: bool
    base_frame: str
    joint_ids: list[int]
    gripper_id: int
    workspace_m: list[list[float]]
    joint_pulse_limits: dict[str, list[int]]
    execution_mode: str
    interpolation: str
    velocity_limits_enforced: bool
    acceleration_limits_enforced: bool
    gripper_open_pulse: float
    gripper_closed_pulse: float

@dataclass(frozen=True,kw_only=True)
class GetJointStateRequest(Request):
    pass

@dataclass(frozen=True,kw_only=True)
class GetJointStateResult(Result):
    simulated: bool
    physical_pulses: dict[str, int]
    acquired_at: float
    unit: str

@dataclass(frozen=True,kw_only=True)
class SetJointPulsesRequest(Request):
    pulses: dict[str, int]
    duration_s: float = 3.0
    expected_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class SetJointPulsesResult(Result):
    simulated: bool
    command_completed: bool
    physical_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    step: str | None = field(default=None,metadata={"omit_none":True})
    target_reached: bool

@dataclass(frozen=True,kw_only=True)
class OffsetJointPulsesRequest(Request):
    joint_id: int
    delta_pulse: int
    duration_s: float = 3.0

@dataclass(frozen=True,kw_only=True)
class OffsetJointPulsesResult(Result):
    simulated: bool
    command_completed: bool
    physical_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    step: str | None = field(default=None,metadata={"omit_none":True})
    target_reached: bool

@dataclass(frozen=True,kw_only=True)
class GripperStateRequest(Request):
    pass

@dataclass(frozen=True,kw_only=True)
class GripperStateResult(Result):
    simulated: bool
    opening: float
    pulse: int | None = field(default=None,metadata={"omit_none":True})
    acquired_at: float
    backend: str | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class SetGripperRequest(Request):
    settle_steps: int | None = field(default=None,metadata={"omit_none":True})
    opening: float
    duration_s: float = 0.8
    expected_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class SetGripperResult(Result):
    release_scope: str | None = field(default=None, metadata={"omit_none":True})
    release_requirement: dict | None = field(default=None, metadata={"omit_none":True})
    target_opening: float | None = None
    stable: bool | None = None
    steps_used: int | None = None
    simulated: bool
    opening: float
    pulse: int | None = field(default=None,metadata={"omit_none":True})
    acquired_at: float
    command_completed: bool
    target_reached: bool
    physical_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    backend: str | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class ArmPoseRequest(Request):
    pass

@dataclass(frozen=True,kw_only=True)
class ArmPoseResult(Result):
    simulated: bool
    position_m: list[float]
    orientation_xyzw: list[float]
    frame_id: str
    physical_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    backend: str | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class ForwardKinematicsRequest(Request):
    pulses: dict[str, int]

@dataclass(frozen=True,kw_only=True)
class ForwardKinematicsResult(Result):
    simulated: bool
    position_m: list[float]
    orientation_xyzw: list[float]
    frame_id: str

@dataclass(frozen=True,kw_only=True)
class InverseKinematicsRequest(Request):
    position_m: list[float]
    pitch_deg: float

@dataclass(frozen=True,kw_only=True)
class InverseKinematicsResult(Result):
    simulated: bool
    pulses: dict[str, int]
    initial_pulses: dict[str, int]
    target_position_m: list[float]
    predicted_position_m: list[float]
    frame_id: str
    pitch_deg: float
    pitch_error_deg: float | None = field(default=None,metadata={"omit_none":True})
    collision_checked: bool

@dataclass(frozen=True,kw_only=True)
class PlanArmMoveRequest(Request):
    position_m: list[float]
    pitch_deg: float
    duration_s: float = 3.0

@dataclass(frozen=True,kw_only=True)
class PointCloudRequest(Request):
    frame: str = 'sensor'

@dataclass(frozen=True,kw_only=True)
class PointCloudResult(Result):
    simulated: bool
    artifact_id: str
    points_path: str
    metadata_path: str
    format: str
    point_count: int
    frame_id: str
    acquired_at: float
    physical_pulses: dict[str, int] | None = field(default=None,metadata={"omit_none":True})
    backend: str | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class TransformPointsRequest(Request):
    points_m: list[list[float]]
    source_frame: str
    target_frame: str

@dataclass(frozen=True,kw_only=True)
class TransformPointsResult(Result):
    simulated: bool
    points_m: list[list[float]]
    frame_id: str

@dataclass(frozen=True,kw_only=True)
class PixelToBaseRequest(Request):
    artifact_id: str
    x: int
    y: int

@dataclass(frozen=True,kw_only=True)
class PixelToBaseResult(Result):
    simulated: bool
    position_m: list[float]
    frame_id: str

@dataclass(frozen=True,kw_only=True)
class MoveTipRequest(Request):
    orientation_xyzw: list[float] | None = field(default=None,metadata={"omit_none":True})
    speed_scale: float | None = field(default=None,metadata={"omit_none":True})
    position_m: list[float]
    yaw_rad: float | None = field(default=None,metadata={"omit_none":True})
    pitch_rad: float | None = field(default=None,metadata={"omit_none":True})

@dataclass(frozen=True,kw_only=True)
class MoveTipResult(Result):
    plate_retreat_of: str | None = field(default=None, metadata={"omit_none":True})
    reused: bool | None = field(default=None, metadata={"omit_none":True})
    source_operation_id: str | None = field(default=None, metadata={"omit_none":True})
    step: int | None = field(default=None, metadata={"omit_none":True})
    executed_target_position_m: list[float] | None = field(default=None, metadata={"omit_none":True})
    orientation_xyzw: list[float] | None = None
    target_position_m: list[float] | None = None
    command_completed: bool | None = None
    command_may_have_been_sent: bool | None = None
    translation_error_m: float | None = None
    rotation_error_rad: float | None = None
    elapsed_s: float | None = None
    steps_used: int | None = None
    termination_reason: str | None = None
    simulated: bool
    position_m: list[float]
    frame_id: str
    target_reached: bool
