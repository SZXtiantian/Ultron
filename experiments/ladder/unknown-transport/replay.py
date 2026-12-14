"""Replay issued commands and test the next archived waypoint. No device, model or new sensor data."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from agentic.config import Config, initialize
from agentic.kernel.runtime import Kernel
from agentic.kernel.services.physical_evidence import measured_attempt
from agentic.kernel.services.world_state import WorldState
from agentic.sdk.errors import AgenticError


def contract(role):
    return NS(metadata={'physical_contract':dict(device='ladder',role=role,inspection_axis=2,
                                                 position_resolution_m=.005)})


def replay(folder,out):
    trace,=(folder/'runs/evaluations').glob('*/trace.json')
    history=folder/'world-history.jsonl'
    data=json.loads(trace.read_bytes())
    ops=data['operations']
    by_id={o['id']:o for o in ops}
    entries=[json.loads(s) for s in history.read_bytes().splitlines()]
    steps={r['related_operation_id']:r['control_step'] for r in entries
           if r['entity']=='operation' and r['state_after']['state']=='succeeded'}
    checks=[o for o in ops if o['capability']=='evidence.verify' and o['state']=='succeeded'
            and o['result'].get('effect')=='payload_held']
    result=[]
    for grip in ops:
        if grip['capability']!='robot.set_gripper' or (grip['result'] or {}).get('target_opening')!=0:continue
        gid=grip['id']
        close_step=steps[gid]
        later=[o for o in ops if o.get('started_at') and o['started_at']>=grip['finished_at']]
        end=next((o['started_at'] for o in later if o['capability']=='robot.set_gripper'),float('inf'))
        moves=[o for o in later if o['started_at']<end and o['capability']=='robot.move_tip'
               and o['state']=='succeeded' and not o['result'].get('reused')]
        if not moves:continue
        lift=moves[0]
        first=next((o for o in checks if lift['finished_at']<=o['started_at']<end),None)
        if not first:continue
        failure=next((o for o in checks if first['finished_at']<o['started_at']<end and
                      o['result']['status']=='FAIL' and
                      o['result']['active_references']['grip_operation_id']==gid),None)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'kernel'
            kernel=Kernel(Config(initialize(root)))
            world=kernel.effects.world=kernel.world=WorldState(kernel,root)
            effects=kernel.effects
            store=world.store
            owner=grip['task_id']
            world.reset(entries[0]['episode_id'])
            attempt=measured_attempt(ops[:ops.index(grip)+1],gid)
            plan=by_id[attempt['plan_operation']]['result']
            path=next(p for p in [plan['operation_plan'],*plan.get('alternatives',[])]
                      if p['candidate_id']==attempt['candidate'])
            contact=by_id[attempt['motion_operation']]
            arm,hand=contract('cartesian'),contract('aperture')
            effects.after(NS(**contact),arm,contact['params'],dict(contact['result']))
            effects.before(NS(**grip),hand,grip['params'])
            effects.after(NS(**grip),hand,grip['params'],dict(grip['result']))
            wkey=(attempt['object_id'],'held_by','gripper')
            # Load only recorded SWS provenance, up to each event. Do not reissue
            # locate, motion or inference, or synthesize missing artifact files.
            version=0
            def advance(until,drain=False):
                nonlocal version
                step=steps[until['id']]
                cutoff=until['finished_at']
                with store.transaction() as db:
                    for o in ops:
                        if o.get('finished_at') and o['finished_at']<=cutoff:
                            db.execute('INSERT OR IGNORE INTO native_operations VALUES(?,?,?)',
                                       (o['id'],owner,json.dumps(o)))
                    for a in data['artifacts']:
                        if a['acquired_at']<=cutoff and a['acb_id']==owner:
                            db.execute('INSERT OR IGNORE INTO native_artifacts VALUES(?,?,?,?)',
                                       (a['artifact_id'],a['operation_id'],owner,json.dumps(a)))
                    end_version=max(r['state_version'] for r in entries if r['related_operation_id']==until['id']
                                    and r['entity']=='operation' and r['state_after']['state']=='succeeded')
                    if drain:
                        # Scheduler.wait_for_retention consumes delayed SAM3 for this
                        # exposure before admission, never a later control step.
                        end_version=max([end_version]+[r['state_version'] for r in entries
                            if r['entity']=='stream' and r['control_step']==step])
                    for r in entries:
                        if not version<r['state_version']<=end_version or r['control_step']>step:continue
                        if r['entity'] not in ('robot','stream','binding','resource','object'):continue
                        db.execute('INSERT INTO world_history VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (r['episode_id'],r['control_step'],r['state_version'],r['entity'],r['object_id'],
                             r['observation_ref'],None,json.dumps(r['state_after']),r['related_operation_id'],r['timestamp']))
                    version=end_version
                world._restore(world.episode)
                world.version=max(version,world.version)
                assert world.latest_device_step==step
            advance(grip)
            binding=world.bindings[gid]
            source=world.resources[binding['handle']]
            assert (binding['owner_acb'],binding['contact_operation'],binding['plan_operation'],
                    binding['candidate'],source.artifact,source.instance,source.producer_object)==(
                    owner,contact['id'],attempt['plan_operation'],attempt['candidate'],attempt['before'],
                    attempt['instance_id'],attempt['object_id'])
            wkey=(world.canonical(wkey[0]),*wkey[1:])
            closed=next(r['state_after'] for r in entries if r['entity']=='relation' and
                        r['related_operation_id']==gid and r['state_after']['predicate']=='held_by'
                        and r['state_after']['status']=='UNKNOWN')
            assert closed['subject']==wkey[0] and world.robot['operation_id']==gid
            world.relations[wkey]=dict(closed,**world._grip_scope(binding,close_step))
            def admit(params):
                try:
                    effects.before(NS(task_id=owner,id='offline-only'),arm,dict(params))
                except AgenticError as err:
                    return dict(allowed=False,code=err.code,reason=str(err),details=err.details)
                return dict(allowed=True)
            for o in sorted([*moves,first]+([failure] if failure else []),key=lambda o:o['finished_at']):
                if o['finished_at']>(failure or first)['finished_at']:break
                if o in moves:
                    check=admit(o['params'])
                    if o is lift:assert check['allowed'],check
                    advance(o)
                    effects.after(NS(**o),arm,dict(o['params']),dict(o['result']))
                    world.on_operation(NS(**o))
                    continue
                advance(o)
                r=o['result']
                if r['status']=='PASS':
                    assert effects.confirm_retention(owner,world.robot['artifact_id'],o['started_at'],o['finished_at'],gid)
                elif 'grip_context' in r:
                    effects.invalidate_retention(owner,gid,uncertain=r['status']=='UNKNOWN'
                                                 or bool(r.get('release_blocked')),observed_at=o['started_at'])
                world.on_operation(NS(**o))
                waiting=world.latest_perception_step<world.latest_device_step
                if waiting:advance(o,drain=True)
                rel=world.retention(owner,gid)
                if (rel and rel['monitor_status']!='LOST' and
                        (waiting or rel['last_processed_step']<world.latest_device_step)):
                    peers=[x for x in world.objects.values() if x['last_seen_step']==world.latest_device_step]
                    rel=world.relations[wkey]=world._retention_sample(rel,world.latest_device_step,peers)
                assert rel and rel['candidate']==attempt['candidate']
                next_name=('release' if world.robot['operation_id']!=lift['id'] else
                           'clearance' if 'clearance' in path else 'transit')
                desired=path[next_name]
                original=next((c for c in ops if c['capability']=='robot.move_tip' and
                      c['created_at']>=o['finished_at'] and c['created_at']<end and
                      all(c['params'].get(k)==desired[k] for k in ('position_m','orientation_xyzw','speed_scale'))),None)
                decision=admit(desired)
                row=dict(case=folder.name,episode=world.episode,step=world.latest_device_step,
                    grip=gid,plan=attempt['plan_operation'],candidate=attempt['candidate'],
                    close_step=close_step,lift_id=lift['id'],lift_step=steps[lift['id']],
                    measured_lift_mm=1000*(lift['result']['position_m'][2]-world.frames[close_step]['tcp_position_m'][2]),
                    target_reached=lift['result']['target_reached'],tcp_error_mm=1000*lift['result']['translation_error_m'],
                    verification_id=o['id'],archived_status=r['status'],archived_reason=r['reason'],
                    waited_for_stream=waiting,current_status=rel['status'],monitor_status=rel['monitor_status'],
                    waypoint=next_name,input=desired,decision=decision,
                    historical_same_command=original and dict(id=original['id'],state=original['state'],
                        error=(original['error'] or {}).get('code')))
                if r['status']=='FAIL':
                    assert decision.get('code')=='precondition_failed' and not admit(desired)['allowed'],row
                if folder.name=='B02' and steps[o['id']]==152:assert decision['allowed'],row
                if folder.name=='B04':
                    assert not decision['allowed'] and decision['details'].get('recheck')=='placement.plan',row
                    args=dict(before=world.robot['artifact_id'],instance_id=wkey[0],destination_id=path['destination_id'])
                    row['recheck_inputs']=args
                    row['current_instances']=[(world.measurement(i) or {}).get('instance_id')
                                              for i in (wkey[0],path['destination_id'])]
                    try:world.remaining_inputs(owner,args.copy())
                    except FileNotFoundError as err:row['recheck']='missing archived file '+str(Path(err.filename).relative_to(root))
                    except ValueError as err:row['recheck']=str(err)
                    else:row['recheck']='inputs available; no planner executed'
                result.append(row)
    print(folder.name,[(r['step'],r['archived_status'],r['waypoint'],r['decision'].get('code','ALLOW')) for r in result])
    if folder.name=='B05':assert sum(r['archived_status']=='FAIL' for r in result)==3
    assert result
    out.mkdir(parents=True,exist_ok=True)
    (out/(folder.name+'.json')).write_text(json.dumps(dict(
        sources={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (trace,history)},
        mode='offline admission only',results=result),indent=2,ensure_ascii=False),encoding='utf8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    for label in ('B02','B04','B05'):replay(args.archive/label,args.output)
