"""Closed-loop transfer of one uniquely localized block to a base-frame table point."""
import math
from agentic.protocol.codec import to_data
from agentic.sdk.errors import AgenticError


def criterion(color, destination):
    return 'placed:'+color+'@'+','.join(format(float(v),'.5f') for v in destination)


async def transfer(sdk,context,color,destination,inspect=False):
    from .main import COLORS, observe, prepare, execute_step, check_reference

    if color not in COLORS or not isinstance(destination,list) or len(destination)!=3 or any(
            type(v) not in (int,float) or not math.isfinite(v) for v in destination):
        raise AgenticError('arguments','Expected a supported color and a base-frame XYZ destination')
    config=context.config()
    model=to_data(await sdk.robot.model())
    if not all(lo<=v<=hi for v,(lo,hi) in zip(destination,model['workspace_m'])):
        raise AgenticError('arguments','Destination outside configured workspace')
    refs,adaptations=[],[]
    goal=criterion(color,destination)

    def result(status,reason=None,retry=False):
        return dict(status=status,effect_verified=status=='completed',criterion=goal,
                    handoff_required=status=='handoff_required',verifier='pick_block.rgbd_release.v1',
                    evidence_refs=list(refs),safe_to_retry=retry,local_adaptations=list(adaptations),
                    **({'failure_type':reason} if reason else {}))

    async def locate():
        obs=await observe(sdk,context,color,model,config)
        refs.append(obs['artifact_id'])
        return obs['position_m']

    async def move(position):
        planned=to_data(await sdk.robot.plan_arm_move(position,config['pitch_deg'],duration_s=config['arm_duration_s']))
        state=to_data(await sdk.robot.get_joint_state())
        check_reference(state['physical_pulses'],planned['initial_pulses'])
        moved=to_data(await sdk.robot.execute_arm_plan(planned['id']))
        if not moved['target_reached']:
            raise AgenticError('transfer_unknown','Arm feedback did not confirm planned position')

    async def open_gripper():
        state=to_data(await sdk.robot.get_joint_state())
        opened=to_data(await sdk.robot.set_gripper(1.,duration_s=config['gripper_duration_s'],expected_pulses=state['physical_pulses']))
        if not opened['target_reached']:
            raise AgenticError('transfer_unknown','Release was not confirmed')

    async def inspect_scene():
        point=await locate()
        gripper=to_data(await sdk.robot.gripper_state())
        pose=to_data(await sdk.robot.arm_pose())
        free=gripper['opening']>=.94 and math.dist(pose['position_m'],point)>.025
        if free and math.dist(point,destination)<=.008:
            return result('completed')
        on_table=abs(point[2]-destination[2])<=.008
        return result('unknown','observation',retry=free and on_table)

    try:
        if inspect:
            return await inspect_scene()
        if to_data(await sdk.robot.gripper_state())['opening']<.94:
            return result('unknown','initial_gripper_not_open')
        clearance=config['clearance_m']
        if clearance<.025:
            return result('handoff_required','insufficient_tracking_clearance')
        retries=context.execution['budget']['max_local_retries']
        for attempt in range(retries+1):
            plan=await prepare(sdk,context,color,config)
            start=plan['observation']['position_m']
            refs.append(plan['observation']['artifact_id'])
            if abs(start[2]-destination[2])>.008:
                return result('handoff_required','destination_table_height')
            for step in plan['steps']:
                await execute_step(sdk,context,plan,step)
            lifted=list(plan['positions']['descend'])
            lifted[2]+=clearance
            await move(lifted)
            point=await locate()
            expected=[start[0],start[1],start[2]+clearance]
            if math.dist(point,expected)<=.008:
                break
            if math.dist(point,start)>.008:
                return result('unknown','object_tracking_lost')
            await open_gripper()
            if attempt==retries:
                return result('handoff_required','grasp_recovery_exhausted')
            adaptations.append('reobserve_and_relocalize')
        offset=lifted[2]-point[2]
        above=[destination[0],destination[1],destination[2]+offset+clearance]
        release=[destination[0],destination[1],destination[2]+offset]
        await move(above)
        carried=await locate()
        if math.dist(carried,[destination[0],destination[1],destination[2]+clearance])>.008:
            return result('unknown','object_tracking_lost')
        await move(release)
        await open_gripper()
        await move(above)
        return await inspect_scene()
    except AgenticError as exc:
        return result('unknown',exc.code)
