"""CPU replay of recorded SWS commits, with no model or device execution."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
from unittest.mock import patch

repo=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(repo),str(repo/'agentic/adapters')]
from agentic.adapters.robot_ladder import LadderRobot
from agentic.config import Config, initialize
from agentic.execution.acb.verification import VerificationDaemon
from agentic.kernel.catalog import Catalog
from agentic.kernel.runtime import Kernel
from agentic.kernel.services.world_state import WorldState
from agentic.sdk.errors import AgenticError

WINDOWS = [('umb14-B05',104,111),('umb14-B05',168,176),('umb14-B02',145,152),
           ('udgv14-B02',89,96),('umb14-B04',26,32)]


def audit_cloud(world,root,record):
    """Independently repeat the original projection and support fit in scratch space."""
    import numpy as np
    import shutil
    from agentic.adapters.rgbd_evidence import load_frame
    from agentic.adapters.instance_geometry import measure
    info,digest=world._instance_data(record.artifact,record.instance)
    folder=world.root/'var/data/photos'/record.artifact
    header=json.loads((folder/'metadata.json').read_bytes())
    frame=world.frames[record.step]
    assert (header['episode_id'],header['artifact_id'],header['step'],header['frame_id'])==(
        record.episode,record.artifact,record.step,frame['camera_id'])
    assert digest==record.metadata_digest and record.producer_object==info['object_id']
    image,xyz=load_frame(folder)
    mask=world._array(record.artifact,record.mask,mask=True)
    out=root/'projection'/record.artifact
    out.mkdir(parents=True)
    shutil.copyfile(folder/'metadata.json',out/'metadata.json')
    replayed=measure(out.parent,dict(before=record.artifact,target=info['region']),
                     image,xyz,lambda *_:mask)
    points=world._array(record.artifact,record.cloud)
    actual=np.load(out.parent/replayed['point_cloud_ref'],allow_pickle=False)
    assert np.array_equal(points,actual),record.cloud
    assert abs(replayed['support_z_m']-info['support_z_m'])<1e-9
    return dict(step=record.step,handle=record.handle,points=len(points),mask_pixels=int(mask.sum()),
                support_z_m=replayed['support_z_m'],cloud_exact=True)


async def replay(folder,start,end,root):
    trace=json.loads((folder/'trace.json').read_bytes())
    rows=list(map(json.loads,(folder/'world-history.jsonl').read_bytes().splitlines()))
    ops={op['id']:op for op in trace['operations']}
    frames={r['control_step']:r['state_after'] for r in rows if r['entity']=='robot'}
    gid=frames[start]['operation_id']
    grip=ops[gid]
    owner=grip['task_id']
    kernel=Kernel(Config(initialize(root)))
    kernel.catalog=Catalog()
    LadderRobot(kernel.config).register(kernel.catalog)
    world=kernel.effects.world=kernel.world=WorldState(kernel,root)
    world.root=folder.resolve()  # Only immutable photos. Ledger and journal are temporary.
    store=world.store
    episode=frames[start]['episode_id']
    world.reset(episode)
    with patch('agentic.execution.acb.store.uid',return_value=owner):
        store.create('offline',gid,'replay',[],{})
    lease=store.acquire(owner,'replay',120)
    daemon=VerificationDaemon(kernel,store.read(owner),lease)
    daemon._schedule=lambda:None  # isolate physical evidence, never invent a VLM verdict
    arm=kernel.catalog.get('robot.move_tip')
    hand=kernel.catalog.get('robot.set_gripper')
    cutoff=next(r['state_version'] for r in rows if r['entity']=='binding' and r['related_operation_id']==gid)
    with store.transaction() as db:
        for op in ops.values():
            if op['task_id']==owner and op['finished_at'] and op['finished_at']<=grip['finished_at']:
                db.execute('INSERT INTO native_operations VALUES(?,?,?)',(op['id'],owner,json.dumps(op)))
        for a in trace['artifacts']:
            if a['acb_id']==owner and a['acquired_at']<=grip['finished_at']:
                db.execute('INSERT OR IGNORE INTO native_artifacts VALUES(?,?,?,?)',
                           (a['artifact_id'],a['operation_id'],owner,json.dumps(a)))
        for r in rows:
            if r['state_version']<=cutoff and r['entity'] in ('robot','object','resource','binding','stream'):
                db.execute('INSERT INTO world_history VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (episode,r['control_step'],r['state_version'],r['entity'],r['object_id'],
                     r['observation_ref'],None,json.dumps(r['state_after']),r['related_operation_id'],r['timestamp']))
    world._restore(episode)
    world.version=cutoff
    binding=world.bindings[gid]
    source=world.resources[binding['handle']]
    contact=ops[binding['contact_operation']]
    plan=ops[binding['plan_operation']]
    for f in world.frames.values():
        op=ops.get(f['operation_id'])
        if op:world._motion_owners[op['id']]=op['task_id']
    effect=kernel.effects
    effect.after(NS(**contact),arm,contact['params'],dict(contact['result']))
    effect.before(NS(**grip),hand,grip['params'])
    effect.after(NS(**grip),hand,grip['params'],dict(grip['result']))
    held=next(r['state_after'] for r in rows if r['entity']=='relation' and r['related_operation_id']==gid
              and r['state_after']['predicate']=='held_by')
    assert held['subject']==world.canonical(source.producer_object) and held['status']=='UNKNOWN'
    world.relations[held['subject'],'held_by','gripper']=dict(held,**world._grip_scope(binding,start))
    events={}
    for r in rows:
        if r['state_version']>cutoff and r['control_step']<=end:
            events.setdefault(r['state_version'],[]).append(r)
    await daemon.start()
    try:
        world.operation_notice(NS(**plan))
        world.operation_notice(NS(**grip))
        await asyncio.sleep(0)
        ctx=daemon.current
        assert ctx and ctx.grip_operation_id==gid
        timing=[]
        for batch in events.values():
            step=batch[0]['control_step']
            changes=[]
            for r in batch:
                kind,a,opid=r['entity'],r['state_after'],r['related_operation_id']
                if kind=='robot':
                    op=ops[a['operation_id']]
                    assert op['task_id']==owner
                    world._motion_owners[op['id']]=owner
                    world.frames[step]=a
                    world.latest_device_step=step
                    changes.append((kind,None,a))
                elif kind=='stream':
                    assert a['session_id']==world.session_id
                    world.latest_perception_step=step
                    if step>=start:
                        timing.append(dict(step=step,device_step=world.latest_device_step,
                                           exposure=frames[step]['timestamp'],commit=r['timestamp']))
                elif kind=='resource' and a['producer_object']==source.producer_object:
                    assert a['producer_operation']==opid
                    changes.append((kind,a['handle'],a))
                elif kind=='object' and a['object_id']==source.producer_object:
                    changes.append((kind,a['object_id'],a))
                elif kind=='operation' and a['state']=='succeeded' and opid==frames[step]['operation_id']:
                    move=ops[opid]
                    if move['capability']=='robot.move_tip':
                        with store.transaction() as db:
                            db.execute('INSERT INTO native_operations VALUES(?,?,?)',(opid,owner,json.dumps(move)))
                        effect.after(NS(**move),arm,move['params'],dict(move['result']))
                        world.on_operation(NS(**move))
                        world.operation_notice(NS(**move))
            if changes:
                world.commit(step,changes,batch[0]['related_operation_id'])
                await asyncio.sleep(0)
                await daemon.measurements.join()
            if world.latest_perception_step==end:break
        assert world.latest_perception_step==world.latest_device_step==end
        assert not ctx.model_call_count
        failure=ctx.failure_event
        blocked=None
        recovery=None
        if failure:
            result=plan['result']
            route=next(p for p in [result['operation_plan'],*result.get('alternatives',[])]
                       if p['candidate_id']==binding['candidate'])
            from agentic.kernel.services.physical_evidence import accepted_feedback,unsuccessful_grasps
            import os
            accepted=accepted_feedback(store.read(owner),episode)
            failures=unsuccessful_grasps(kernel.acbs.agent.history(owner),accepted)
            assert len(accepted)==1 and accepted[0]['ref']==failure['recovery_from'],failure
            assert any(r['operation_id']==failure['recovery_from'] for r in failures)
            recovery=dict(accepted=accepted[0],binding=binding)
            if os.getenv('ULTRON_TEST_WIDOWX_URDF'):
                from agentic.adapters.instance_geometry import local_retreat
                from agentic.adapters.rgbd_evidence import load_frame
                f=accepted[0]
                params=dict(frame=world.robot,urdf=os.environ['ULTRON_TEST_WIDOWX_URDF'],
                            source=world.resource(binding['handle'],owner)[1],current=world.measurement(f['target']),
                            approach=route['approach'],contact=f['contact']['position_m'],
                            direction=f['contact']['approach_direction'],visibility=.8,
                            distances_m=[.02,.04,.06],visited=[],fallback=False)
                recovery['reset_check']=local_retreat(world.root/'var/data/photos',params,load_frame)
                from agentic.kernel.services.physical_evidence import register_failure
                assert not register_failure(world,owner,gid,event=failure)
                assert len(accepted_feedback(store.read(owner),episode))==1
                # Stop at the dispatch boundary. No post-archive image or device acknowledgement.
                kernel.config.vision.update(kinematics_urdf=params['urdf'],geometry_python=sys.executable)
                class AdmissionOnly(Exception):pass
                async def probe(row,who,name,args):
                    assert name=='robot.set_gripper' and args['opening']==1.
                    effect.before(NS(task_id=owner,owner=who,id='offline-only'),hand,args)
                    recovery['first_admitted_command']=dict(name=name,args=args,origin=who['source'])
                    raise AdmissionOnly
                agent=kernel.acbs.agent
                if recovery['reset_check']['ready']:
                    with patch.object(agent,'call',probe):
                        try:await agent._recover(store.read(owner),lease)
                        except AdmissionOnly:pass
                    assert recovery.get('first_admitted_command'),store.read(owner).get('error')
                    assert store.read(owner)['grasp_recovery']['failures'][gid]['claimed']
            try:
                effect.before(NS(task_id=owner,id='admission-only'),arm,dict(route.get('clearance') or route['transit']))
            except AgenticError as exc:
                blocked=dict(code=exc.code,details=exc.details)
            assert blocked and blocked['code']=='precondition_failed' and failure['kernel_accepted']
    finally:
        await daemon.stop()
        await kernel.scheduler.shutdown()
    log=list(map(json.loads,(daemon.directory/'verification-events.jsonl').read_bytes().splitlines()))
    assert not any(row['kind']=='event_error' for row in log)
    empty=[row for row in log if row.get('measurement')=='empty']
    assert empty and all(m['available'] for m in empty),empty[:1]
    relative=[(r['observed_step'],r.get('match_ratio')) for r in log if r.get('measurement')=='relative']
    link=next(o for o in world.objects.values() if o['object_id']==source.producer_object)
    assert relative and all(ratio is not None for _,ratio in relative)
    records=[source]+[r for r in world.resources.values() if start<=r.step<=end
                     and r.producer_object==source.producer_object and r.session_id==source.session_id]
    assert sorted(r.step for r in records[1:])==list(range(start,end+1))
    audit=[audit_cloud(world,root,r) for r in records]
    measurements=[]
    for r in empty:
        step=r['observed_step']
        f=frames[step]
        measurements.append(dict(step=step,lift_m=f['tcp_position_m'][2]-frames[start]['tcp_position_m'][2],
            **{k:r.get(k) for k in ('artifact_id','resource_handle','points','opening','support_before_m',
               'support_now_m','on_support','surface_distance_m','extent_error_m','at_source','separation_m',
               'tolerance_m','separated','consecutive')}))
    return dict(case=folder.name,start=start,end=end,episode=episode,grip=gid,source=source.handle,
        source_step=source.step,track=link['track_id'],object_id=source.producer_object,session=world.session_id,
        projection_check=audit,measurement_timing=timing,relative_match=relative,measurements=measurements,
        daemon_status=ctx.status,model_calls=ctx.model_call_count,failure=failure,
        published_utc=datetime.fromtimestamp(failure['published_at'],timezone.utc).isoformat() if failure else None,
        admission_probe=blocked,recovery=recovery)


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    results=[]
    for name,start,end in WINDOWS:
        with tempfile.TemporaryDirectory() as tmp:
            row=await replay(args.archive/name,start,end,Path(tmp)/'kernel')
        print(name,start,row['daemon_status'],(row['failure'] or {}).get('observed_step'))
        results.append(row)
    args.output.write_text(json.dumps(results,indent=2,allow_nan=False)+'\n')
    assert results[0]['failure'] and results[0]['failure']['observed_step']<=111
    assert all(row['failure'] is None for row in results[2:])
    assert all(ratio==0 for _,ratio in results[2]['relative_match'])


if __name__=='__main__':
    asyncio.run(main())
