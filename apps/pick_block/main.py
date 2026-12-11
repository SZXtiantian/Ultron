"""Color-block business workflow. All hardware access goes through generic SDK."""
from copy import deepcopy
from agentic.protocol.codec import to_data
import math
import time
import uuid
from agentic.sdk.errors import AgenticError
from .perception import COLORS,select


async def observe(sdk,context,color,model,config):
    cloud=to_data(await sdk.robot.point_cloud(frame='base'))
    return select(cloud,context,color,model,config['minimum_points'])


def check_reference(actual,expected):
    if any(k not in actual or abs(actual[k]-v)>5 for k,v in expected.items()):
        raise AgenticError('arm_state_changed','App reference pose differs from current physical state')


async def prepare(sdk,context,color,config):
    model=to_data(await sdk.robot.model());before=to_data(await sdk.robot.snapshot())
    observation=await observe(sdk,context,color,model,config)
    surface=observation['position_m'];depth=config['grasp_depth_m']
    positions={'pregrasp':[surface[0],surface[1],surface[2]+config['clearance_m']],
               'descend':[surface[0],surface[1],surface[2]-depth]}
    preflight={}
    for name,position in positions.items():
        checked=to_data(await sdk.robot.plan_arm_move(position,config['pitch_deg'],duration_s=config['arm_duration_s']))
        check_reference(checked['initial_pulses'],observation['joint_pulses'])
        preflight[name]=checked
    steps=['open','pregrasp','descend','close']
    if abs(observation['joint_pulses'][str(model['gripper_id'])]-model['gripper_open_pulse'])<=15:steps=steps[1:]
    plan={'id':uuid.uuid4().hex,'workflow_version':3,'color':color,'created_at':time.time(),'state':'planned','next_step':0,'steps':steps,
          'observation':observation,'physical_pulses':observation['joint_pulses'],'observation_pulses':observation['joint_pulses'],
          'positions':positions,'preflight':preflight,'settings':config,'model':model,'before':before,'results':[],
          'simulated':observation['simulated'],'grasp_verified':False,'collision_checked':False}
    context.save(plan['id'],plan)
    return plan


def load(context,plan_id,color):
    if plan_id is None:raise AgenticError('app_state','An explicit App plan_id is required')
    plan=context.load(plan_id)
    if plan.get('workflow_version')!=3 or plan.get('id')!=plan_id or plan.get('color')!=color or not 0<=time.time()-plan['created_at']<600:
        raise AgenticError('app_plan_expired','App plan expired or color mismatched')
    return plan


async def verify(sdk,plan):
    age=time.time()-plan['observation']['acquired_at']
    if not -.5<=age<=plan['settings']['observation_ttl_s']:
        raise AgenticError('app_observation_expired','Initial localization expired; submit a new task, no automatic recapture')
    state=to_data(await sdk.robot.get_joint_state());check_reference(state['physical_pulses'],plan['physical_pulses'])


async def execute_step(sdk,context,plan,step):
    index=plan['next_step']
    if plan['state'] in ('fault','pending','recovered','completed') or index>=len(plan['steps']) or plan['steps'][index]!=step:
        raise AgenticError('app_step_order','App steps must execute once in order; faults cannot auto-resume')
    await verify(sdk,plan)
    arm_plan=None
    if step in plan['positions']:
        arm_plan=to_data(await sdk.robot.plan_arm_move(plan['positions'][step],plan['settings']['pitch_deg'],duration_s=plan['settings']['arm_duration_s']))
        check_reference(arm_plan['initial_pulses'],plan['physical_pulses'])
    plan['state']='pending';context.save(plan['id'],plan)
    try:
        if arm_plan is not None:result=to_data(await sdk.robot.execute_arm_plan(arm_plan['id']))
        else:result=to_data(await sdk.robot.set_gripper(1. if step=='open' else 0.,duration_s=plan['settings']['gripper_duration_s'],expected_pulses=plan['physical_pulses']))
        if step=='open' and not result['target_reached']:raise AgenticError('gripper_feedback','Gripper did not open to target')
        if step=='close' and result['opening']>.96:raise AgenticError('gripper_feedback','Gripper did not visibly close')
    except BaseException as error:
        plan['state']='fault'
        plan['error']=error.to_dict() if isinstance(error,AgenticError) else {'code':'interrupted','message':'App interrupted; inspect before recovery'}
        context.save(plan['id'],plan)
        raise
    plan['physical_pulses']=result['physical_pulses'];plan['next_step']+=1
    plan['results'].append({'step':step,'result':result})
    plan['state']='completed' if plan['next_step']==len(plan['steps']) else 'planned'
    context.save(plan['id'],plan)
    return result


async def workflow(sdk,color,mode='execute',plan_id=None,step=None,downward_m=None,context=None):
    if context is None:raise AgenticError('app_context','pick_block needs its runtime App context')
    if not isinstance(color,str) or color not in COLORS:raise AgenticError('color','Choose red, green, blue or yellow')
    modes={'plan','execute','step','status','recover','refine_height'}
    if not isinstance(mode,str) or mode not in modes:raise AgenticError('arguments','Unsupported pick_block mode')
    if (step is not None and (mode!='step' or not isinstance(step,str))) or (downward_m is not None and mode!='refine_height'):
        raise AgenticError('arguments','Step and height parameters cannot be used with another App mode')
    if plan_id is not None and (not isinstance(plan_id,str) or len(plan_id)!=32 or any(c not in '0123456789abcdef' for c in plan_id)):
        raise AgenticError('arguments','Invalid App plan ID')
    required={'robot.model','robot.snapshot','robot.point_cloud','robot.get_joint_state','robot.inverse_kinematics',
              'robot.plan_arm_move','robot.execute_arm_plan','robot.set_gripper','robot.set_joint_pulses'}
    if not required<={c['name'] for c in await sdk.catalog()}:raise AgenticError('capability_unavailable','Generic robot capabilities missing')
    if mode in ('plan','execute'):
        if plan_id is not None or step is not None or downward_m is not None:raise AgenticError('arguments','New App task does not accept an old plan or step')
        plan=await prepare(sdk,context,color,context.config())
    else:plan=load(context,plan_id,color)
    if mode=='status':return deepcopy(plan)
    if mode=='recover':
        actual=to_data(await sdk.robot.get_joint_state())
        result=to_data(await sdk.robot.set_joint_pulses({k:v for k,v in plan['observation_pulses'].items() if k!='10'},
                    duration_s=plan['settings']['arm_duration_s'],expected_pulses=actual['physical_pulses']))
        plan['state']='recovered';plan['physical_pulses']=result['physical_pulses'];context.save(plan['id'],plan)
        return {'plan_id':plan['id'],'status':'observation_pose_restored','movement':result,'simulated':plan['simulated']}
    if mode=='refine_height':
        if (type(downward_m) not in (int,float) or not math.isfinite(downward_m) or not 0<downward_m<=.02 or
            plan['state']!='planned' or plan['next_step']>=len(plan['steps']) or plan['steps'][plan['next_step']]!='close' or
            plan['settings']['grasp_depth_m']+downward_m>.04):raise AgenticError('app_height','Cannot adjust this plan or height')
        await verify(sdk,plan)
        target=list(plan['positions']['descend']);target[2]-=downward_m
        to_data(await sdk.robot.plan_arm_move(target,plan['settings']['pitch_deg'],duration_s=plan['settings']['arm_duration_s']))
        plan['positions']['descend']=target;plan['settings']['grasp_depth_m']+=downward_m
        plan['steps'].insert(plan['next_step'],'descend');context.save(plan['id'],plan)
        return deepcopy(plan)
    if mode=='plan':return deepcopy(plan)
    if mode=='step':
        if step is None:raise AgenticError('arguments','Explicit App step required')
        await execute_step(sdk,context,plan,step)
        return deepcopy(plan)
    for name in plan['steps']:await execute_step(sdk,context,plan,name)
    return {'status':'grip_sequence_completed','color':color,'plan_id':plan['id'],'observation':plan['observation'],
            'steps':plan['results'],'before':plan['before'],'lifted':False,'placed':False,'grasp_verified':False,
            'requires_operator_verification':True,'simulated':plan['simulated']}


async def run(sdk,color,mode='execute',plan_id=None,step=None,downward_m=None,context=None,destination_m=None):
    if context is None:raise AgenticError('app_context','pick_block needs its runtime App context')
    if mode in ('transfer','inspect_transfer'):
        from .transfer import transfer
        if any(v is not None for v in (plan_id,step,downward_m)):
            raise AgenticError('arguments','Transfer requires a fresh observation')
        async with context.scope(sdk,'execution'):
            return await transfer(sdk,context,color,destination_m,inspect=mode=='inspect_transfer')
    if destination_m is not None:
        raise AgenticError('arguments','Destination only applies to transfer modes')
    if mode in ('execute','step','recover'):
        async with context.scope(sdk,'execution'):
            return await workflow(sdk,color,mode,plan_id,step,downward_m,context)
    return await workflow(sdk,color,mode,plan_id,step,downward_m,context)
