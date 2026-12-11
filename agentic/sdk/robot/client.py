"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from typing import Any
from agentic.sdk.invocation import Call,Method
from agentic.sdk.contracts import CONTRACTS
from .types import (
    ArmPlan,
    ArmPoseRequest,
    ArmPoseResult,
    ExecuteArmPlanRequest,
    ExecuteArmPlanResult,
    ForwardKinematicsRequest,
    ForwardKinematicsResult,
    GetJointStateRequest,
    GetJointStateResult,
    GripperStateRequest,
    GripperStateResult,
    InverseKinematicsRequest,
    InverseKinematicsResult,
    ModelRequest,
    ModelResult,
    MoveRequest,
    MoveResult,
    MoveTipRequest,
    MoveTipResult,
    OffsetJointPulsesRequest,
    OffsetJointPulsesResult,
    PixelToBaseRequest,
    PixelToBaseResult,
    PlanArmMoveRequest,
    PlanRelativeMoveRequest,
    PointCloudRequest,
    PointCloudResult,
    SetGripperRequest,
    SetGripperResult,
    SetJointPulsesRequest,
    SetJointPulsesResult,
    SnapshotRequest,
    SnapshotResult,
    StatusRequest,
    StatusResult,
    TransformPointsRequest,
    TransformPointsResult,
)

class RobotSDK:
    def __init__(self,channel):self._channel=channel

    def status(self)->Call[StatusResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.status'], StatusRequest, StatusResult),
            StatusRequest(),
        )

    def snapshot(self)->Call[SnapshotResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.snapshot'], SnapshotRequest, SnapshotResult),
            SnapshotRequest(),
        )

    def move(self, distance_m:float)->Call[MoveResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.move'], MoveRequest, MoveResult),
            MoveRequest(distance_m=distance_m),
        )

    def plan_relative_move(self, dx_m:float=0.0, dy_m:float=0.0, dz_m:float=0.0, duration_s:float=3.0, frame:str='base')->Call[ArmPlan]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.plan_relative_move'], PlanRelativeMoveRequest, ArmPlan),
            PlanRelativeMoveRequest(dx_m=dx_m, dy_m=dy_m, dz_m=dz_m, duration_s=duration_s, frame=frame),
        )

    def execute_arm_plan(self, plan_id:str)->Call[ExecuteArmPlanResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.execute_arm_plan'], ExecuteArmPlanRequest, ExecuteArmPlanResult),
            ExecuteArmPlanRequest(plan_id=plan_id),
        )

    def model(self)->Call[ModelResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.model'], ModelRequest, ModelResult),
            ModelRequest(),
        )

    def get_joint_state(self)->Call[GetJointStateResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.get_joint_state'], GetJointStateRequest, GetJointStateResult),
            GetJointStateRequest(),
        )

    def set_joint_pulses(self, pulses:dict[str, int], duration_s:float=3.0, expected_pulses:dict[str, int] | None=None)->Call[SetJointPulsesResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.set_joint_pulses'], SetJointPulsesRequest, SetJointPulsesResult),
            SetJointPulsesRequest(pulses=pulses, duration_s=duration_s, expected_pulses=expected_pulses),
        )

    def offset_joint_pulses(self, joint_id:int, delta_pulse:int, duration_s:float=3.0)->Call[OffsetJointPulsesResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.offset_joint_pulses'], OffsetJointPulsesRequest, OffsetJointPulsesResult),
            OffsetJointPulsesRequest(joint_id=joint_id, delta_pulse=delta_pulse, duration_s=duration_s),
        )

    def gripper_state(self)->Call[GripperStateResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.gripper_state'], GripperStateRequest, GripperStateResult),
            GripperStateRequest(),
        )

    def set_gripper(self, opening:float, duration_s:float=0.8, expected_pulses:dict[str, int] | None=None, *, settle_steps:int | None=None)->Call[SetGripperResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.set_gripper'], SetGripperRequest, SetGripperResult),
            SetGripperRequest(opening=opening, duration_s=duration_s, expected_pulses=expected_pulses, settle_steps=settle_steps),
        )

    def arm_pose(self)->Call[ArmPoseResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.arm_pose'], ArmPoseRequest, ArmPoseResult),
            ArmPoseRequest(),
        )

    def forward_kinematics(self, pulses:dict[str, int])->Call[ForwardKinematicsResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.forward_kinematics'], ForwardKinematicsRequest, ForwardKinematicsResult),
            ForwardKinematicsRequest(pulses=pulses),
        )

    def inverse_kinematics(self, position_m:list[float], pitch_deg:float)->Call[InverseKinematicsResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.inverse_kinematics'], InverseKinematicsRequest, InverseKinematicsResult),
            InverseKinematicsRequest(position_m=position_m, pitch_deg=pitch_deg),
        )

    def plan_arm_move(self, position_m:list[float], pitch_deg:float, duration_s:float=3.0)->Call[ArmPlan]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.plan_arm_move'], PlanArmMoveRequest, ArmPlan),
            PlanArmMoveRequest(position_m=position_m, pitch_deg=pitch_deg, duration_s=duration_s),
        )

    def point_cloud(self, frame:str='sensor')->Call[PointCloudResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.point_cloud'], PointCloudRequest, PointCloudResult),
            PointCloudRequest(frame=frame),
        )

    def transform_points(self, points_m:list[list[float]], source_frame:str, target_frame:str)->Call[TransformPointsResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.transform_points'], TransformPointsRequest, TransformPointsResult),
            TransformPointsRequest(points_m=points_m, source_frame=source_frame, target_frame=target_frame),
        )

    def pixel_to_base(self, artifact_id:str, x:int, y:int)->Call[PixelToBaseResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.pixel_to_base'], PixelToBaseRequest, PixelToBaseResult),
            PixelToBaseRequest(artifact_id=artifact_id, x=x, y=y),
        )

    def move_tip(self, position_m:list[float], yaw_rad:float | None=None, pitch_rad:float | None=None, *, orientation_xyzw:list[float] | None=None, speed_scale:float | None=None)->Call[MoveTipResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['robot.move_tip'], MoveTipRequest, MoveTipResult),
            MoveTipRequest(position_m=position_m,yaw_rad=yaw_rad,pitch_rad=pitch_rad,orientation_xyzw=orientation_xyzw,speed_scale=speed_scale),
        )
