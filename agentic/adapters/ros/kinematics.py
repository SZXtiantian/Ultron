"""Vendor IK calculation seeded by measured joints, never by command caches.

Runs only inside the isolated ROS worker. Read the live model before solving;
never mutate the model in the running ROS node or publish servo state.
"""
import math


class Kinematics:
    def __init__(self,worker):
        self.worker=worker

    def solve(self,initial,position,pitch):
        from kinematics_msgs.srv import GetLink,GetJointRange
        from kinematics import transform
        from kinematics import inverse_kinematics as ik
        from agentic.sdk.errors import AgenticError

        payload=self.worker.payload
        link=self.worker.call(GetLink,payload['link_service'],GetLink.Request()).data
        ranges=self.worker.call(GetJointRange,payload['joint_range_service'],GetJointRange.Request()).data
        lengths=[getattr(link,k) for k in ('base_link','link1','link2','link3','end_effector_link')]
        joints=[getattr(ranges,'joint'+str(i)) for i in range(1,6)]
        bounds=[[j.min,j.max] for j in joints]
        if (any(not math.isfinite(v) or v<=0 for v in lengths) or
            any(not all(math.isfinite(v) for v in b) or b[0]>=b[1] for b in bounds)):
            raise AgenticError('kinematics_model','Live ROS kinematics model is invalid')
        # These globals belong to this short-lived worker, not the ROS service.
        ik.set_link(*lengths)
        ik.set_joint_range(*bounds,'deg')
        solutions=ik.get_ik(list(position),float(pitch),[max(-90.,pitch-3),min(90.,pitch+3)],.2)
        candidates=[]
        for solution in solutions:
            for values in transform.angle2pulse(solution[0],False):
                if len(values)!=5 or any(not math.isfinite(v) or not 0<=v<=1000 for v in values):continue
                pulses={str(i):int(v) for i,v in enumerate(values,1)}
                pulses['5']=initial['5']
                if any(not payload['joint_pulse_limits'][k][0]<=v<=payload['joint_pulse_limits'][k][1]
                       for k,v in pulses.items()):continue
                cost=sum(abs(v-initial[k]) for k,v in pulses.items())
                candidates.append((cost,tuple(pulses.values()),pulses))
        if not candidates:raise AgenticError('ik_unreachable','No IK solution within configured joint limits')
        # Deterministic tie breaking. Caller still checks FK, pose error and fresh feedback.
        return min(candidates,key=lambda item:item[:2])[2]
