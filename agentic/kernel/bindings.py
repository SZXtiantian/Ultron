"""Explicit built-in execution profiles. Never infer queue or effect from spelling."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Profile:
    queue: str | None
    kind: str

PROFILES={
    'llm.chat':Profile('model','model'),
    'memory.remember':Profile('memory','write'),
    'memory.search':Profile('memory','query'),
    'memory.forget':Profile('memory','write'),
    'system.info':Profile(None,'query'),
    'system.sleep':Profile(None,'timer'),
    'robot.pixel_to_base':Profile('perception','query'),
    'robot.move_tip':Profile('manipulation','command'),
    'robot.status':Profile('manipulation','query'),
    'robot.model':Profile('manipulation','query'),
    'robot.snapshot':Profile('perception','artifact'),
    'robot.point_cloud':Profile('perception','artifact'),
    'robot.transform_points':Profile('perception','query'),
    'robot.get_joint_state':Profile('manipulation','query'),
    'robot.gripper_state':Profile('manipulation','query'),
    'robot.arm_pose':Profile('manipulation','query'),
    'robot.forward_kinematics':Profile('manipulation','compute'),
    'robot.inverse_kinematics':Profile('manipulation','compute'),
    'robot.plan_arm_move':Profile('manipulation','plan'),
    'robot.plan_relative_move':Profile('manipulation','plan'),
    'robot.execute_arm_plan':Profile('manipulation','command'),
    'robot.set_joint_pulses':Profile('manipulation','command'),
    'robot.offset_joint_pulses':Profile('manipulation','command'),
    'robot.set_gripper':Profile('manipulation','command'),
    'robot.move':Profile('manipulation','command'),
}

def check_profiles():
    from agentic.sdk.contracts import CONTRACTS
    from agentic.kernel.requests import KINDS
    from agentic.kernel.queues import DOMAINS
    if set(PROFILES)!=set(CONTRACTS):raise ValueError('Every SDK contract must have exactly one explicit execution profile')
    if any(p.kind not in KINDS for p in PROFILES.values()):raise ValueError('Invalid execution profile kind')
    if any(p.queue is not None and p.queue not in DOMAINS for p in PROFILES.values()):raise ValueError('Invalid execution profile queue')
