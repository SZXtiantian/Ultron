"""Robot operation service and resource policy, independent of ROS imports."""
from agentic.kernel.catalog import builtin
from agentic.kernel.services.robot_resources import RobotResources

class RobotService:
    def __init__(self,control,*,camera=None,discovery=None,simulated=False):
        self.control=control;self.camera=camera or control;self.discovery=discovery or control;self.simulated=simulated
    async def status(self):
        return await self.discovery.status()
    async def snapshot(self):return await self.camera.snapshot()
    async def move(self, distance_m):
        return await self.control.move(distance_m=distance_m)
    async def model(self):
        return await self.control.model()
    async def get_joint_state(self):
        return await self.control.get_joint_state()
    async def forward_kinematics(self, pulses):
        return await self.control.forward_kinematics(pulses=pulses)
    async def arm_pose(self):
        return await self.control.arm_pose()
    async def inverse_kinematics(self, position_m, pitch_deg):
        return await self.control.inverse_kinematics(position_m=position_m,pitch_deg=pitch_deg)
    async def set_joint_pulses(self, pulses, duration_s=3.0, expected_pulses=None):
        return await self.control.set_joint_pulses(pulses=pulses,duration_s=duration_s,expected_pulses=expected_pulses)
    async def offset_joint_pulses(self, joint_id, delta_pulse, duration_s=3.0):
        return await self.control.offset_joint_pulses(joint_id=joint_id,delta_pulse=delta_pulse,duration_s=duration_s)
    async def gripper_state(self):
        return await self.control.gripper_state()
    async def set_gripper(self, opening, duration_s=0.8, expected_pulses=None):
        return await self.control.set_gripper(opening=opening,duration_s=duration_s,expected_pulses=expected_pulses)
    async def plan_arm_move(self, position_m, pitch_deg, duration_s=3.0):
        return await self.control.plan_arm_move(position_m=position_m,pitch_deg=pitch_deg,duration_s=duration_s)
    async def plan_relative_move(self, dx_m=0.0, dy_m=0.0, dz_m=0.0, duration_s=3.0, frame='base'):
        return await self.control.plan_relative_move(dx_m=dx_m,dy_m=dy_m,dz_m=dz_m,duration_s=duration_s,frame=frame)
    async def execute_arm_plan(self, plan_id):
        return await self.control.execute_arm_plan(plan_id=plan_id)
    async def point_cloud(self, frame='sensor'):
        return await self.control.point_cloud(frame=frame)
    async def transform_points(self, points_m, source_frame, target_frame):
        return await self.control.transform_points(points_m=points_m,source_frame=source_frame,target_frame=target_frame)
    def register(self,registry):
        policy=RobotResources(self.simulated)
        names=('status','snapshot','move','model','get_joint_state','set_joint_pulses','offset_joint_pulses',
               'gripper_state','set_gripper','arm_pose','forward_kinematics','inverse_kinematics',
               'plan_arm_move','plan_relative_move','execute_arm_plan','point_cloud','transform_points')
        for name in names:
            if name not in ('status','snapshot') and (self.control is None or not hasattr(self.control,name)):continue
            usage=policy.envelope(name)
            summary=None
            if not self.simulated and name=='execute_arm_plan':summary=self.control.approval
            elif not self.simulated and name in ('set_joint_pulses','offset_joint_pulses','set_gripper'):
                summary=lambda params,kind=name:self.control.control_approval(kind,params)
            registry.register(builtin('robot.'+name,usage.resources,getattr(self,name),simulated=self.simulated,approval_summary=summary,
                resource_resolver=lambda params,method=name:policy.usage(method,params),uncertain_resources=usage.uncertain))
