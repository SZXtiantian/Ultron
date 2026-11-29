"""Configured command bounds and target-duration semantics; no trajectory generator."""
from agentic.sdk.errors import AgenticError


def profile(config):
    opening=config.get('gripper_open_pulse',150);closed=config.get('gripper_closed_pulse',650)
    if any(type(v) is not int or not 0<=v<=1000 for v in (opening,closed)) or opening==closed:
        raise AgenticError('configuration','Invalid gripper pulse calibration')
    limits={str(i):[0,1000] for i in range(1,6)};limits['10']=sorted([opening,closed])
    overrides=config.get('joint_pulse_limits',{})
    if not isinstance(overrides,dict) or set(overrides)-limits.keys():
        raise AgenticError('configuration','Unknown joint pulse limits')
    for joint,bounds in overrides.items():
        if (not isinstance(bounds,list) or len(bounds)!=2 or
            any(type(v) is not int or not 0<=v<=1000 for v in bounds) or bounds[0]>=bounds[1]):
            raise AgenticError('configuration','Invalid pulse bounds for joint '+joint)
        if joint=='10' and not all(bounds[0]<=v<=bounds[1] for v in (opening,closed)):
            raise AgenticError('configuration','Gripper calibration exceeds joint bounds')
        if joint!='10':limits[joint]=list(bounds)
    return {'gripper_open_pulse':opening,'gripper_closed_pulse':closed,'joint_pulse_limits':limits,
            'execution_mode':'target_duration','interpolation':'controller',
            'velocity_limits_enforced':False,'acceleration_limits_enforced':False}


def plan_semantics():
    return {'execution_mode':'target_duration','interpolation':'controller',
            'checked_constraints':{'joint_limits':True,'endpoint_workspace':True,'kinematics':True,
                                   'path':False,'collision':False,'velocity':False,'acceleration':False}}
