"""Evidence selection and a CPU perception capability under Kernel admission."""
import asyncio
import json
from pathlib import Path
import re
from agentic.kernel.identity import verifying_evidence

from agentic.sdk.errors import AgenticError
from agentic.sdk.contracts import identifier


def binding_for(history, target, before=None, binding_id=None):
    def terms(s):
        return set(re.findall(r'[^\W_]+',s.casefold()))
    for op in reversed(history):
        if op['capability']=='perception.locate' and op['state']=='succeeded':
            info=op['result']
            if info.get('status')=='PASS' and info['name'].casefold()==target.casefold() and (not binding_id or op['id']==binding_id) and (not before or info['observation_id']==before):
                source=next((o for o in history if o['state']=='succeeded' and isinstance(o.get('result'),dict)
                             and o['result'].get('image_available') and o['result'].get('artifact_id')==info['observation_id']),None)
                if source:
                    return op,dict(**info['region'],artifact_id=info['observation_id'],source_operation_id=source['id'],
                                   instance_id=info['instance_id'])
        if op['capability']!='evidence.bind_targets' or op['state']!='succeeded':
            continue
        if binding_id and op['id']!=binding_id:
            continue
        candidates=[b for b in op['result']['bindings'] if b['state']=='BOUND'
                    and (not before or b['artifact_id']==before)]
        exact=[b for b in candidates if b['name'].casefold()==target.casefold()]
        matches=exact or [b for b in candidates if terms(target) and terms(target)<=terms(b['name'])]
        if len(matches)==1:
            return op, matches[0]
    return None


def sensor_verdict(feedback, fields, target):
    """Fields have meaning only when the installed device declares their semantics."""
    if fields.get('slip') and feedback.get(fields['slip']) is True:
        return 'FAIL','measured_slip'
    if fields.get('contact') and feedback.get(fields['contact']) is False:
        return 'FAIL','measured_no_contact'
    identity=feedback.get(fields.get('object_id'))
    if fields.get('contact') and feedback.get(fields['contact']) is True and identity is not None:
        if identity==target:
            return 'PASS','contact_and_identified_payload'
        return 'FAIL','different_identified_payload'
    return 'UNKNOWN','opening_and_command_receipt_do_not_identify_payload'


def support_reference(history, key, name, binding_id=None):
    """Resolve an owned detection. A name can identify an anchor only if unique."""
    matches={}
    for op in reversed(history):
        info=op.get('result') or {}
        if op['capability']!='perception.locate' or op['state']!='succeeded' or info.get('status')!='PASS':continue
        stable=info.get('object_id') or info.get('instance_id')
        if key:
            if key in (stable,info.get('instance_id')):return op
        elif binding_id and op['id']==binding_id:return op
        elif not binding_id and name and info['name'].casefold()==name.casefold():
            matches.setdefault(stable,op)
    return next(iter(matches.values())) if len(matches)==1 else None


def measured_attempt(history,grip_id):
    """Join the journal's measured contact to a unique offered model candidate."""
    import math
    grip=next((o for o in history if o['id']==grip_id and o['capability']=='robot.set_gripper'),None)
    if not grip or (grip.get('result') or {}).get('target_opening')!=0.:return None
    moves=[o for o in history if o['capability']=='robot.move_tip' and o.get('finished_at')
           and o['finished_at']<=grip['started_at']]
    if not moves:return None
    move=max(moves,key=lambda r:r['finished_at'])
    pose=move.get('result') or {}
    if not pose.get('target_reached') or not pose.get('orientation_xyzw'):return None
    for op in reversed(history):
        if op['capability']!='grasp.plan' or not op.get('finished_at') or op['finished_at']>move['started_at']:continue
        plan=op.get('result') or {}
        matches=[c for c in plan.get('candidates',[]) if c.get('candidate_id') and
            math.dist(c['position_m'],pose['position_m'])<.005 and
            abs(sum(a*b for a,b in zip(c['orientation_xyzw'],pose['orientation_xyzw'])))>math.cos(.10/2)]
        if len(matches)==1:
            c=matches[0]
            return dict(candidate=c['candidate_id'],plan_operation=op['id'],close_operation=grip_id,
                        motion_operation=move['id'],observed_contact=pose,gripper_receipt=grip['result'],
                        before=plan['observation_id'],object_id=plan['object_id'],point_cloud_ref=plan['point_cloud_ref'],
                        proposals_ref=plan['proposals_ref'],features=c['features'],sample_index=c['sample_index'])
    return None


def unsuccessful_grasps(history):
    """Match a confirmed empty grasp to a measured descent and a previously offered candidate."""
    by_id={op['id']:op for op in history}
    rejected=[]
    for verify in history:
        value=verify.get('result') or {}
        if verify['capability']=='robot.move_tip' and value.get('command_completed') and value.get('target_reached') is False:
            # A received terminal pose is safe to use as feedback. A lost
            # command acknowledgement has no such interpretation.
            target=value.get('target_position_m')
            if not target:continue
            for plan in reversed(history):
                if plan['capability']!='grasp.plan' or not plan.get('finished_at') or plan['finished_at']>verify['started_at']:continue
                p=plan.get('result') or {}
                candidates=[c for c in p.get('candidates',[]) if c.get('model_pose') and
                            any(sum((a-b)**2 for a,b in zip(target,c[k]))<1.e-10 for k in ('position_m','approach_m'))]
                if len(candidates)==1:
                    c=candidates[0]
                    rejected.append(dict(object_id=p.get('object_id'),model_pose=c['model_pose'],features=c.get('features'),
                        candidate_id=c['candidate_id'],position_m=c['position_m'],axis_fraction=c['axis_fraction'],
                        axis_yaw_rad=None,width_m=c['width_m'],reason='measured_motion_miss',operation_id=verify['id']))
                    break
            continue
        if verify['capability']!='evidence.verify' or value.get('effect')!='payload_held' or value.get('status')!='FAIL':continue
        grips=[by_id[k] for k in value.get('source_operation_ids',[]) if k in by_id and by_id[k]['capability']=='robot.set_gripper']
        if not grips:continue
        grip=grips[-1]
        moves=[o for o in history if o['capability']=='robot.move_tip' and o['state']=='succeeded' and o['finished_at']<=grip['started_at']]
        if not moves:continue
        pose=moves[-1]['result']
        if not pose.get('target_reached'):continue
        import math
        for op in reversed(history):
            p=op.get('result') or {}
            if op['capability']!='grasp.plan' or op['state']!='succeeded' or op['finished_at']>grip['started_at']:continue
            for c in p.get('candidates',[]):
                if math.dist(c['position_m'],pose['position_m'])<=.005:
                    if c.get('orientation_xyzw') is not None:
                        q=pose.get('orientation_xyzw') or (moves[-1].get('params') or {}).get('orientation_xyzw')
                        if not q or abs(sum(a*b for a,b in zip(q,c['orientation_xyzw'])))<math.cos(.10/2):
                            continue
                    observed=next((x['result'] for x in reversed(history) if x['capability']=='perception.locate'
                                   and x['state']=='succeeded' and x['result'].get('instance_id')==p.get('instance_id')), {})
                    rejected.append(dict(object_id=p.get('object_id'),axis_fraction=c['axis_fraction'],yaw_rad=c.get('yaw_rad'),
                                         model_pose=c.get('model_pose'),candidate_id=c.get('candidate_id'),features=c.get('features'),
                                         axis_yaw_rad=observed.get('yaw_rad'),width_m=c.get('width_m'),
                                         position_m=c['position_m'],reason='confirmed_empty_or_lost',operation_id=verify['id']))
                    break
            else:continue
            break
    return rejected


class PerceptionWorker:
    """A private adapter process. Admission and operation ownership stay in the Kernel."""
    def __init__(self,python,model_root,runtime,adapter='sam3'):
        self.python=python
        self.root=model_root
        self.runtime=runtime
        self.lock=asyncio.Lock()
        self.process=None
        self.adapter=adapter

    async def close(self):
        process,self.process=self.process,None
        if process is not None and process.returncode is None:
            try:process.kill()
            except ProcessLookupError:pass
            await process.wait()

    async def request(self,store,params):
        async with self.lock:
            if self.process is None or self.process.returncode is not None:
                script=Path(__file__).resolve().parents[2]/'adapters'/(self.adapter+'_ladder.py')
                log=self.runtime/'var/log'/(self.adapter+'-worker.log')
                log.parent.mkdir(parents=True,exist_ok=True)
                with log.open('ab') as stream:
                    self.process=await asyncio.create_subprocess_exec(
                        self.python,'-u',str(script),str(store),str(self.root),
                        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=stream,limit=2**20)
            try:
                self.process.stdin.write(json.dumps(params).encode()+b'\n')
                await self.process.stdin.drain()
                line=await asyncio.wait_for(self.process.stdout.readline(),None if verifying_evidence() else 90)
                if not line:raise ValueError('segmenter_exited')
                return json.loads(line)
            except asyncio.CancelledError:
                await self.close()
                raise
            except (OSError,ValueError,asyncio.TimeoutError):
                await self.close()
                return dict(status='UNKNOWN',reason=self.adapter+'_worker_unavailable',method=self.adapter)


async def compare(kernel, python, params):
    from agentic.kernel.identity import identity
    parent=kernel.scheduler.operations[identity.get()['operation_id']]
    frames=[params[k] for k in ('before','after','object_frame') if k in params]
    store=(kernel.config.root/'var/data/photos').resolve()
    with kernel.acbs.store.connection() as db:
        for frame in frames:
            if not identifier(frame) or not db.execute(
                    'SELECT 1 FROM native_artifacts WHERE acb=? AND id=?',(parent.task_id,frame)).fetchone():
                raise AgenticError('evidence','Expected an image owned by the calling ACB')
            directory=store/frame
            if directory.resolve()!=directory or any((directory/f).is_symlink() for f in ('frame.jpg','rgbd.npz')):
                raise AgenticError('evidence','Invalid camera artifact path')
    if params.get('operation')=='grasp.plan':
        backend=params.get('backend') or kernel.config.vision.get('grasp_backend','geometry')
        if backend=='graspgenx':
            if 'section' in params or params.get('exclude_sections'):
                return dict(status='UNKNOWN',reason='section_indices_require_geometry_backend',candidates=[])
            if kernel.discovery.graspgenx is None:
                return dict(status='UNKNOWN',reason='graspgenx_not_configured',candidates=[])
            params['_adaptation']=kernel.config.vision.get('grasp_adaptation','zero')
            params['_seed']=kernel.config.vision.get('grasp_seed')
            return await kernel.discovery.graspgenx.request(store,params)
    if params.get('operation') in (None,'perception.locate','geometry.spatial_relation'):
        backend=params.get('backend') or kernel.config.vision.get('instance_segmenter','grabcut')
        if backend=='sam3':
            worker=getattr(kernel.discovery,'sam3',None)
            if worker is None:return dict(status='UNKNOWN',reason='sam3_not_configured')
            return await worker.request(store,params)
    worker=Path(__file__).resolve().parents[2]/'adapters/rgbd_evidence.py'
    child=await asyncio.create_subprocess_exec(python,str(worker),str(store),
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    try:
        out,err=await asyncio.wait_for(child.communicate(json.dumps(params).encode()),None if verifying_evidence() else 20)
        if child.returncode:
            raise AgenticError('perception_unavailable','Registered RGB-D worker did not return a result')
        return json.loads(out)
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
