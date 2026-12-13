"""Read-only Layout 17 replay with an isolated Kernel. Never connects to a robot."""
import argparse
import tempfile,asyncio,sqlite3,json,shutil

from types import SimpleNamespace as NS
from pathlib import Path
from agentic.config import Config,initialize
from agentic.kernel.runtime import Kernel
from agentic.kernel.services.physical_evidence import retention_binding
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("case",type=Path,help="Original 82db326 case directory containing runtime/")
parser.add_argument("--recorded-vlm-error",action="store_true",help="Also replay archived invalid output without inference")
parser.add_argument("--controls",type=Path,help="Archive directory containing ctrl.zip, e3.zip and e3-mechanics.csv")
parser.add_argument("--loss",type=Path,help="Archived streaming run containing bench/loss and reports/loss.jsonl")
args=parser.parse_args()
Path('reports').mkdir(exist_ok=True)

class Archive:
 def __init__(self):
    base=args.case
    self.temp=tempfile.TemporaryDirectory(dir='/tmp')
    root=Path(self.temp.name)/'runtime'
    shutil.copytree(base/'runtime/config',root/'config')
    self.k=Kernel(Config(initialize(root)))
    w=self.w=self.k.world
    data=base/'runtime/var/data'
    (root/'var/data/photos').mkdir(exist_ok=True)
    for p in (data/'photos').iterdir():
        if p.is_dir():shutil.copytree(p,root/'var/data/photos'/p.name,ignore=shutil.ignore_patterns('grasp-*'))
    self.db=sqlite3.connect('file:'+str(data/'acb/control.sqlite3')+'?mode=ro',uri=True)
    self.ops=[json.loads(x[0]) for x in self.db.execute('select body from native_operations order by rowid')]
    self.fid=json.loads((data/'world_state/current.json').read_text())['episode_id']
    w.reset(self.fid)
    self.frames={};self.tracks={};self.streams={}
    for step,entity,body,op in self.db.execute('select control_step,entity,state_after,related_operation_id from world_history order by rowid'):
        state=json.loads(body)
        if entity=='robot':self.frames[step]=state
        if entity=='stream':self.streams[step]=(op,state)
        if entity=='object' and state.get('track_id') is not None and state['visible'] and state['last_seen_step']==step:
            self.tracks.setdefault(step,[]).append(state)
    self.init=[o for o in self.ops if o['capability']=='perception.locate' and (o['result'] or {}).get('step')==0 and o['result'].get('status')=='PASS']
 def op(self,oid):return next(o for o in self.ops if o['id'].startswith(oid))
 def sensor(self,step):
    w=self.w;w.latest_device_step=step;w.frames[step]=w.robot=self.frames[step]
    w.commit(step,[('robot',None,self.frames[step])])
 def stream(self,step,tracks=None):
    oid,result=self.streams[step]
    self.w.accept(NS(id=oid,result=dict(result,tracks=self.tracks[step] if tracks is None else tracks),
        error=None,state='succeeded',queue_wait_s=0,finished_at=0))
 def start(self,order='locate',tracks=None):
    self.sensor(0)
    if order=='video':self.stream(0,tracks)
    for o in self.init:self.w.on_operation(NS(**o))
    if order!='video':self.stream(0,tracks)
 def go(self,to):
    for s in range(self.w.latest_perception_step+1,to+1):
        self.sensor(s);self.stream(s)


from agentic.kernel.services.physical_evidence import grip_context,measured_attempt
from rgbd_evidence import assess
a=Archive()
w=a.w
v=a.op('49ebf1f')
history=[o for o in a.ops if o.get('finished_at') and o['finished_at']<=v['started_at']]
def inputs(o):
 return json.loads(a.db.execute("select body from native_inputs where id=?",(o['id'],)).fetchone()[0])
g=v["result"]["active_references"]
grip=a.op(g["grip_operation_id"])
pose=a.op(g["pose_operation_id"])
photo=a.op(v['result']['source_operation_id'])
op=next(o for o in a.ops if o['capability']=='perception.compare_instance' and o['owner']['call_id']==v['id'])
p=inputs(op)
request=inputs(v)
# Isolated read-only replay of the earlier ACB receipts through native evidence.verify.
# This kernel has no ladder socket, episode runner, policy, or running agent.
k=a.k;key=grip['task_id']
root=k.config.root
with w.store.transaction() as db:
    entry=a.db.execute('SELECT * FROM parents WHERE id=?',(key,)).fetchone()
    db.execute('insert into parents values('+','.join('?' for _ in entry)+')',entry)
    for row in a.db.execute('select * from native_artifacts where acb=?',(key,)):
        if any(o['id']==row[1] for o in history):db.execute("insert into native_artifacts values(?,?,?,?)",row)
    for event in history:
        db.execute("insert into native_operations values(?,?,?)",(event['id'],key,json.dumps(event)))
    dev=k.effects.device_instance('ladder')
    k.effects.save(db,dev,dict(owner=key,grip_operation=grip['id'],verified=False,retention_pending=True,
      probe_issued=True,opening=grip['result']['opening'],position=pose['result']['position_m']))
a.start('video')
plan=a.op('1ad77c1')
w.on_operation(NS(**plan))
a.go(37)
w.on_operation(NS(**grip))
a.go(46)
print('published',len(w.resources),'bindings',w.bindings)
print('aliases',w.object_aliases)
with w.store.connection() as db:
 assert not db.execute("select 1 from world_history where state_after like '%resource_error%' limit 1").fetchone()
oid=w.canonical(request["object_id"])
assert oid==w.resolve_id(request["object_id"])
target=w.objects[oid]['category']
binding=retention_binding(history,grip,target,None,None,oid,world=w)
assert binding
bind,instance=binding
current=grip_context(history,binding,grip,pose,photo,target)
assert current['object_id']==oid
rec=measured_attempt(history,grip['id'])

assert w.bindings[grip['id']]['handle']==w.bindings[plan['id']]['handle']==instance['resource_handle']
assert instance['object_id']==rec['object_id']!=oid
from agentic.sdk.errors import AgenticError
from agentic.kernel.services.discovery import _visual_result
from rgbd_evidence import instance_mask
from dataclasses import FrozenInstanceError
def reject(fn,exc=ValueError):
    try:fn()
    except exc:return
    raise AssertionError('invalid evidence was accepted')

def counterexamples():
    handle=w.bindings[grip['id']]['handle']
    original,info=w.resource(handle,key)
    assert original.producer_object==rec['object_id'] and original.producer_operation==bind['id']
    assert original.cloud==rec['point_cloud_ref'] and original.mask==info['mask_ref']
    assert info['object_id']!=oid and oid==w.resolve_id(info['instance_id'])
    assert w.measurement(info['instance_id'],original.artifact)['object_id']==info['object_id']
    assert w.measurement(info['instance_id'])['observation_id']==a.frames[46]['artifact_id']
    assert w.measurement(info['instance_id'])['resource_handle']!=handle
    reject(lambda:setattr(original,'producer_object',oid),FrozenInstanceError)
    reject(lambda:w.grasp_source('foreign',rec))
    for field in ('before','object_id','point_cloud_ref','instance_id','motion_operation','plan_operation','candidate','close_operation'):
        reject(lambda:w.grasp_source(key,dict(rec,**{field:'foreign'})))
    for bad in ('foreign',next(o['result']['object_id'] for o in a.init if o['result']['name']!=info['name'])):
        assert retention_binding(history,grip,target,None,None,bad,world=w) is None
    assert retention_binding(history,grip,target,None,pose['id'],oid,world=w) is None
    assert retention_binding(history,grip,target,None,None,oid,world=w)[0] is bind
    assert not w.measurement('foreign',original.artifact)
    assert not w.measurement(original.instance,'foreign')
    record_path=root/'var/data/photos'/original.artifact/('instance-'+original.instance)/'instance.json'
    raw=record_path.read_bytes()
    reject(lambda:instance_mask(record_path.parent.parent,dict(instance,object_id=oid)))
    try:
        record_path.write_bytes(raw+b' ')
        reject(lambda:w.resource(handle,key))
    finally:
        record_path.write_bytes(raw)
    assert w.resource(handle,key)[1]==info
    assert bind['result']['object_id']==original.producer_object and 'raw_object_id' not in bind['result']
    for event in (bind,plan,grip):
        dbrow=a.db.execute('select body from native_operations where id=?',(event['id'],)).fetchone()
        assert json.loads(dbrow[0])==event
    print('exact owner, handle, frame, cloud, instance, motion, candidate, metadata, stale and foreign evidence checks PASS')
    before=len(w.resources)
    w.on_operation(NS(**bind))
    assert len(w.resources)==before
    for field in ('point_cloud_ref','object_id','instance_id','observation_id'):
        invalid=NS(**dict(plan,result=dict(plan['result'],**{field:'foreign'})))
        reject(lambda:w._bind(invalid,None,[]))
    assert w.bindings[grip['id']]['handle']==handle
    for reply in (a.op('2e5d1bd2')['result'],{},dict(content=' '),dict(content='[]'),dict(content='{"verdict":"yes"}'),
                  dict(content='{"verdict":"yes","observation":"ok"}',finish_reason='length')):
        reject(lambda:_visual_result(reply,True))
    print('malformed, empty, historical truncated VLM responses rejected')
    return handle

def restart(handle):
    w.reset('foreign-scene')
    reject(lambda:w.resource(handle,key))
    assert not w.bindings and not w.object_aliases
    w.reset(a.fid)
    assert w.error=='tracking_continuity_lost' and not w.measurement(oid)
    assert w.canonical(rec['object_id'])==oid
    assert w.grasp_source(key,rec)[0].handle==handle
    assert w.measurement(rec['instance_id'],rec['before'])['resource_handle']==handle
    print('restart and scene separation PASS')

def reverse_order():
    # Same producer files. Obtain the locate first, bind the plan, then deliver the stream.
    b=Archive()
    try:
        with b.w.store.transaction() as db:
            for row in a.db.execute('select * from native_artifacts where acb=?',(key,)):
                if any(o['id']==row[1] for o in history):db.execute('insert into native_artifacts values(?,?,?,?)',row)
        b.sensor(0)
        for state,status in [('failed','PASS'),('succeeded','UNKNOWN')]:
            b.w.on_operation(NS(**dict(bind,state=state,result=dict(bind['result'],status=status))))
            assert not b.w.resources
        b.w.on_operation(NS(**bind))
        b.w.on_operation(NS(**plan))
        h=b.w.bindings[plan['id']]['handle']
        assert h==w.bindings[plan['id']]['handle']
        b.stream(0)
        assert b.w.bindings[plan['id']]['handle']==h
        assert b.w.resolve_id(oid)==b.w.resolve_id(rec['object_id'])
        assert len(b.w.resources)>1 and b.w.resource(h,key)[0].producer_object==rec['object_id']
        b.sensor(1)
        one=b.tracks[1][0]
        b.stream(1,[one,one])
        assert (one['instance']['observation_id'],one['instance']['instance_id']) not in b.w.resource_index
        print('both publication orders, late alias, idempotent publish, failed and ambiguous observations PASS')
    finally:
        b.db.close()
        b.temp.cleanup()

handle=counterexamples()
reverse_order()
async def check_service_failure(owner):
    # Feed the real empty/truncated provider body into the service, without a model request.
    calls=[]
    async def archived_response(*args):
        calls.append(True)
        return a.op('2e5d1bd2')['result']
    original=k.acbs.agent.infer
    k.acbs.agent.infer=archived_response
    try:
        for num in range(2):
            token=k.scheduler.submit(key,'evidence.verify',dict(request,methods=['vlm']),
                                     owner=dict(owner,call_id='offline-vlm-error-'+str(num)))
            await k.scheduler.events[token].wait()
            event=k.scheduler.operations[token]
            assert not event.error,event.error
            value=event.result
            assert value['status']=='UNKNOWN' and value['service_error'] and not value['verified'],value['reason']
            assert value['reason']==('truncated_verifier_response' if not num else 'no_new_evidence_after_verifier_error')
            with w.store.transaction() as db:
                db.execute('insert into native_operations values(?,?,?)',(event.id,key,json.dumps(event.to_dict())))
            w.on_operation(event)
            assert not w.retention(key,grip['id'])
            with w.store.connection() as db:
                state=k.effects.state(db,dev)
            assert not state['verified'] and state['retention_pending']
        assert len(calls)==1
        print('archived empty length response suppressed on second request, no physical evidence')
    finally:
        k.acbs.agent.infer=original

async def main():
    owner=dict(source='sdk',session_id=v['owner']['session_id'],acb_id=key,node_id=None,call_id='offline-geometry')
    try:
        if args.recorded_vlm_error:await check_service_failure(owner)
        token=k.scheduler.submit(key,'evidence.verify',dict(request,methods=['geometry']),owner=owner)
        await k.scheduler.events[token].wait()
        receipt=k.scheduler.operations[token]
        if receipt.error:print('parent error',receipt.error)
        r=receipt.result or {}
        print('verify',r.get('status'),r.get('reason'),str(r.get('checks'))[:370])
        print('kernel calls',[(o.capability,o.state,(o.error or {}).get('code')) for o in k.scheduler.operations.values()])
        assert all(o.kind!='command' and o.capability!='llm.chat' for o in k.scheduler.operations.values())
        assert r.get('status')=='PASS' and r['active_references']['grip_operation_id']==grip['id']
        assert r['object_id']==w.canonical(rec['object_id'])
        w.on_operation(receipt)
        monitor=w.retention(key,grip['id'])
        print('initial monitor',monitor and monitor['monitor_status'])
        assert monitor and monitor['monitor_status']=='CONSISTENT' and monitor['anchor_point_cloud_ref']
        geometry=next(c for c in r['checks'] if c['method']=='geometry')
        assert geometry['sam3_inferences']==0
        m=geometry['measurements']
        assert m['source_retained']==0 and abs(m['at_lifted_pose']-.74141876)<1e-6 and abs(m['lift_m']-.0396842)<1e-6
        print('measurements',geometry['measurements'])
        cap=k.catalog.get('robot.move_tip')
        segment=plan['result']['operation_plan']['clearance']
        print('clearance',segment)
        assert k.effects.world is w and cap.metadata['physical_contract']
        k.effects.before(NS(task_id=key,id='offline-clearance'),cap,dict(segment))
        with w.store.connection() as db:
            state=k.effects.state(db,dev)
        assert state['verified'] and not state['transport_needs_check'] and not state['retention_pending']
        reject(lambda:k.effects.before(NS(task_id=key,id='wrong-path'),cap,dict(segment,position_m=[0,0,0])),AgenticError)
        reject(lambda:k.effects.before(NS(task_id='foreign',id='wrong-acb'),cap,dict(segment)),AgenticError)
        print('next clearance admission PASS, unplanned and cross-ACB denied')
        Path('reports/native-replay46.json').write_text(json.dumps(dict(archived_parent=v['id'],request=request,methods=['geometry'],offline_receipt=r,monitor=monitor,bindings=w.bindings,clearance=segment,admission='PASS'),indent=2))
        restart(handle)
    finally:
        await k.discovery.sam3.close()
        await k.scheduler.shutdown()
asyncio.run(main())
a.db.close()
a.temp.cleanup()


if args.controls and args.loss:
    import csv,zipfile
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(args.controls/'ctrl.zip') as z:
        store=Path(tmp)
        ops=json.loads(z.read(next(f for f in z.namelist() if f.endswith('/trace.json'))))['operations']
        old=next(o for o in ops if o['capability']=='perception.compare_instance')
        p=old['params']
        for f in z.namelist():
            path=Path(f)
            if not f.startswith('runtime/var/data/photos/') or '..' in path.parts or path.parts[4] not in (p['before'],p['after']):continue
            if path.name not in ('frame.jpg','metadata.json','rgbd.npz','mask.png','instance.json','points.npy'):continue
            dest=store/Path(*path.parts[4:])
            dest.parent.mkdir(exist_ok=True,parents=True)
            dest.write_bytes(z.read(f))
        plan=next(o['result'] for o in ops if o['capability']=='grasp.plan' and o['result'].get('status')=='PASS')
        p['target'].update(instance_id=plan['instance_id'],object_id=plan['object_id'],position_resolution_m=.005)
        r=assess(store,p)
        print('empty control',r['status'],r['reason'])
        print(str(r.get('measurements'))[:210])
        Path('reports/empty.json').write_text(json.dumps(dict(operation=old['id'],inputs=p,result=r),indent=2))
        assert r['status']=='FAIL' and r['reason']=='target_remains_at_source_after_inspection'

    a=Archive()
    w=a.w
    z=zipfile.ZipFile(args.controls/'e3.zip')
    ops=json.loads(z.read(next(f for f in z.namelist() if f.endswith('/trace.json'))))['operations']
    for p in (args.loss/'bench/loss').iterdir():
     if p.is_dir() and len(p.name)==32:shutil.copytree(p,w.root/'var/data/photos'/p.name)
    stream=[json.loads(l) for l in open(args.loss/'reports/loss.jsonl')]
    dev=[json.loads(x) for x in z.read(next(k for k in z.namelist() if k.endswith('/device.jsonl'))).splitlines()]
    aperture={int(r['step']):float(r['gripper']) for r in csv.DictReader(open(args.controls/'e3-mechanics.csv'))}
    w.reset('loss')
    w.session_id=stream[0]['session_id']
    events=[o for o in ops if o['capability']=='evidence.verify' and o['result']['effect']=='payload_held']
    rows=[]
    for t,o in zip((33,48),events):
     r=stream[t];img=next(e for e in dev if e['after']==t and e['op']=='snapshot')['result']['artifact_id']
     pose=next(e for e in dev if e['after']==t and e['op']=='move_tip')['result']
     w.frames[t]=w.robot=dict(episode_id='loss',step=t,tcp_position_m=pose['position_m'],tcp_orientation_xyzw=pose['orientation_xyzw'],gripper_opening=aperture[t],artifact_id=img,timestamp=o['started_at'],operation_id=o['result']['active_references']['pose_operation_id'])
     w.latest_device_step=t;w.latest_perception_step=t-1
     w.accept(NS(id=r['operation'],state='succeeded',result=r,queue_wait_s=r['queue_s'],finished_at=0))
     if t==33:
      assert o['result']['status']=='PASS'
      oid=next(x for x in w.objects if w.objects[x]['track_id']==0)
      key=(oid,'held_by','gripper')
      w.relations[key]=w._begin_hold(NS(**o),oid,t)
     rows.append(dict(robot=w.robot,relation=w.relations[key]))
     print(t,w.relations[key].get('monitor_status'),w.relations[key].get('metrics'))
    assert o['result']['status']=='FAIL'
    rows.append(w._begin_hold(NS(**o),oid,t))
    print(rows[-1]['monitor_status'])
    Path('reports/slip.json').write_text(json.dumps(rows,indent=2))
    assert rows[0]['relation']['anchor_point_cloud_ref'] and rows[1]['relation']['monitor_status']=='SUSPECTED_LOSS' and rows[-1]['monitor_status']=='LOST'
