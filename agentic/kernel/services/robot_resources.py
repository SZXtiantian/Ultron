"""Audited robot dependencies; backend channels are separate from device state.

State readers share stationary device leases. Servo reads and vendor kinematics
remain serialized on their own ROS channels. No policy starts/stops ROS nodes.
"""
from agentic.kernel.requests import ResourceClaim as Claim,ResourceUsage


class RobotResources:
    def __init__(self,simulated=False):
        self.simulated=simulated
        self.prefix='mock.' if simulated else 'robot.'

    def state(self,name,mode='shared'):return Claim(self.prefix+name,mode)
    def feedback(self):return () if self.simulated else (Claim('ros.servo_bus','capacity'),)
    def kinematics(self):return () if self.simulated else (Claim('ros.kinematics','capacity'),)
    def stationary(self):return tuple(self.state(n) for n in ('arm','gripper','base'))

    def usage(self,method,params):
        # LADDER uses a captured frame for deprojection and arm execution for tip moves.
        method={'pixel_to_base':'snapshot','move_tip':'execute_arm_plan'}.get(method,method)
        if method in ('status','model'):return ResourceUsage(())
        if method=='move':
            return ResourceUsage((self.state('base','exclusive'),),() if self.simulated else (self.prefix+'base',))
        if method=='snapshot':return ResourceUsage((*self.stationary(),self.state('camera')))
        if method=='point_cloud':
            return ResourceUsage((*self.stationary(),self.state('camera'),*self.feedback(),
                                  *(self.kinematics() if params.get('frame','sensor')=='base' else ())))
        if method=='transform_points':
            if params.get('source_frame')==params.get('target_frame'):return ResourceUsage(())
            return ResourceUsage((*self.stationary(),*((Claim('ros.tf','shared'),) if not self.simulated else ())))
        if method=='forward_kinematics':return ResourceUsage(self.kinematics())
        if method in ('get_joint_state','gripper_state'):
            # The current worker reads all six servos even for gripper_state.
            return ResourceUsage((self.state('arm'),self.state('gripper'),*self.feedback()))
        if method in ('arm_pose','inverse_kinematics','plan_arm_move','plan_relative_move'):
            return ResourceUsage((*self.stationary(),*self.feedback(),*self.kinematics()))
        if method=='execute_arm_plan':targets={'1','2','3','4','5'}
        elif method=='set_joint_pulses':targets=set(params['pulses'])
        elif method=='offset_joint_pulses':targets={str(params['joint_id'])}
        elif method=='set_gripper':targets={'10'}
        else:raise ValueError('No robot resource policy: '+method)
        arm=bool(targets-{'10'});gripper='10' in targets
        resources=(self.state('arm','exclusive' if arm else 'shared'),
                   self.state('gripper','exclusive' if gripper else 'shared'),self.state('base'),
                   *self.feedback(),*(self.kinematics() if arm and method!='execute_arm_plan' else ()))
        uncertain=tuple(self.prefix+n for n,changed in (('arm',arm),('gripper',gripper)) if changed and not self.simulated)
        return ResourceUsage(resources,uncertain)

    def envelope(self,method):
        # Every possible argument-dependent claim is published; actual claims are
        # resolved from validated arguments and frozen before queue admission.
        variants={'set_joint_pulses':[{'pulses':{'1':500}},{'pulses':{'10':500}},{'pulses':{'1':500,'10':500}}],
                  'offset_joint_pulses':[{'joint_id':1},{'joint_id':10}],
                  'point_cloud':[{'frame':'sensor'},{'frame':'base'}],
                  'transform_points':[{'source_frame':'a','target_frame':'a'},{'source_frame':'a','target_frame':'b'}]}
        demands={};uncertain=set()
        for params in variants.get(method,[{}]):
            usage=self.usage(method,params);uncertain.update(usage.uncertain)
            for demand in usage.resources:
                old=demands.get(demand.name)
                if old is None or demand.mode=='exclusive':demands[demand.name]=demand
        return ResourceUsage(tuple(demands.values()),tuple(sorted(uncertain)))
