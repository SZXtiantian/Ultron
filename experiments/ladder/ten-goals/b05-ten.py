#!/root/ultron-ladder-native/runs/plate-projection-1215/M/runtime/.venv/bin/python
"""Single B05 LADDER debug run. Never runs from a web request."""
import argparse, ast, asyncio, importlib.util, json, os, shutil, signal
import sys, tempfile, time, uuid
from pathlib import Path
os.umask(0o077)
os.environ.update(CUDA_VISIBLE_DEVICES="0", OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")
sys.dont_write_bytecode = True
HERE=Path(__file__).resolve().parent
BASE=HERE.parent/'plate-projection-1215'
SRC=HERE/'src'
LIVE=HERE.parent/'mtlive'
CFG=HERE/'gen2/runtime/config/agentic.toml'
SECRET=BASE/'M/runtime/config/secrets.env'
scene=json.loads((HERE/'B05-step0.json').read_text())
sys.path.insert(0,str(SRC))
from agentic.config import Config,initialize
from agentic.kernel.runtime import Kernel
from agentic.kernel.taskgraph import TaskGraph
from agentic.execution.acb.planning import PlanningAgent
from agentic.execution.native_ir import compile_graph


def save(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,default=str))
    tmp.replace(path)


def bind(source, current):
    """Resolve only the archived ID literals used in this file against live step 0."""
    if (current.get('error') or current.get('latest_device_step')!=0 or current.get('latest_perception_step')!=0):
        raise ValueError('Step 0 is unavailable: '+str(current.get('error')))
    tree=ast.parse(source)
    literals=[n for n in ast.walk(tree) if isinstance(n,ast.Constant) and isinstance(n.value,str)]
    used={n.value for n in literals}
    def contains(a,b):
        x,y,r,t=a['bbox']
        u,v,w,h=b['bbox']
        return x<=(u+w)/2<=r and y<=(v+h)/2<=t
    mapping={}
    for old in scene['objects']:
        key=old['object_id']
        if key not in used: continue
        matches=[o for o in current['objects'] if o.get('visible') and o.get('position_m')
                 and o.get('status')=='observed' and o.get('last_seen_step')==0 and o.get('bbox')
                 and o['category']==old['category'] and contains(o,old) and contains(old,o)]
        if len(matches)!=1 or matches[0]['object_id'] in mapping.values():
            raise ValueError('Unresolved live binding for '+old['category']+' #'+str(old['track_id'])+' ('+str(len(matches))+' matches)')
        mapping[key]=matches[0]['object_id']
    if not mapping: raise ValueError('Expected source or destination IDs from B05-step0.json')
    # Keep user formatting and line numbers intact. Never modify the input file.
    data=source.encode()
    offsets=[0]
    for line in data.splitlines(True):offsets.append(offsets[-1]+len(line))
    edits=[(offsets[n.lineno-1]+n.col_offset, offsets[n.end_lineno-1]+n.end_col_offset,
            json.dumps(mapping[n.value]).encode()) for n in literals if n.value in mapping]
    for lo,hi,value in sorted(edits,reverse=True): data=data[:lo]+value+data[hi:]
    return data.decode(),mapping


def resume_transfer(source,sid,plan,revision=None):
    """Reuse the same policy suffix after the native ACB has already retried pickup."""
    import textwrap
    tree=ast.parse(source).body[0]
    plate=next(n for n in tree.body if isinstance(n,ast.Assign) and n.targets[0].id=='plate_id')
    body=textwrap.dedent(source[source.index('            missed = False'):source.index('            done.append(sid)')])
    return ('async def main(sdk, apps):\n    '+ast.unparse(plate)+'\n'
            f'    sid = {sid!r}\n    done = []\n'
            f'    op = await sdk.invoke("operation.read", id={plan!r})\n'+
            ('    p = '+repr(revision)+'\n' if revision else '    p = op["result"]["operation_plan"]\n')+
            textwrap.indent(body,'    ')+
            '    return {"done":[sid]}\n')


def retry_unattempted(book,sid,completed_before):
    return (not book['active'] and not book['attempts'].get(sid) and sid not in book['blocked']
            and sid not in book['completed'] and bool(set(book['completed'])-completed_before))


def revisit_no_candidate(book,sid,completed_before):
    """One new scene, already empty after reset. Preserve every failed grasp and quota."""
    from agentic.kernel.services.physical_evidence import recovery_limit
    if (book['active'] or sid in book['completed'] or book['blocked'].get(sid)!='no_legal_candidate'
            or not set(book['completed'])-completed_before or recovery_limit(book,sid)
            or sid in book.get('revisited',[])):return False
    book.setdefault('revisited',[]).append(sid)
    del book['blocked'][sid]
    return True


def same_slot(item,view,reserved):
    import math
    return (item and item['name']==view['name'] and item.get('canonical_object_id') not in reserved
            and math.dist(item['center_m'],view['center_m'])<=.010
            and max(abs(x-y) for x,y in zip(view['extent_m'],item['extent_m']))<=.010)


def replacement_target(world,view,reserved):
    """Rebind an untouched task slot, never merge tracks or transfer receipts."""
    if not view:return
    hits=[]
    for oid,record in world.objects.items():
        if (oid in reserved or not record.get('visible') or record.get('track_id') is None
                or record.get('status')!='observed' or record.get('session_id')!=world.session_id):continue
        item=world.measurement(oid)
        if not same_slot(item,view,reserved):continue
        hits.append(oid)
    if len(hits)==1:return hits[0]


class FilePolicy(PlanningAgent):
    """One file transfer per independent target on the same native ACB lease."""
    async def turn(self,key,lease):
        with self.store.edit(key,lease=lease) as (_,row):
            row.update(status='RUNNING',agent_phase='PLANNING',agent_turn=1)
        async def call(name,**args):
            return await self.call(row,self.owner(row,call='bind-'+name),name,args)
        artifact=(await call('robot.snapshot'))['artifact_id']
        categories=list(dict.fromkeys(o['category'] for o in scene['objects']))
        await call('world.register',artifact_id=artifact,categories=categories)
        state=await call('world.read',artifact_id=artifact)
        save(self.folder/'live-step0.json',state)
        source,mapping=bind(self.source,state)
        save(self.folder/'bindings.json',mapping)
        (self.folder/'bound-policy.py').write_text(source)
        # Keep one ACB and one physical scene. An independent object can
        # proceed after an inconclusive placement only with a free gripper.
        ids=next(n.value for n in ast.parse(source).body[0].body if isinstance(n,ast.Assign)
                 and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='sources')
        goals=ast.literal_eval(ids)
        if len(goals)!=len(set(goals)):raise ValueError('Duplicate source')
        # Independent destinations come from the bound live task, not success receipts.
        from agentic.kernel.services.physical_evidence import recovery_book
        dst=next(ast.literal_eval(n.value) for n in ast.parse(source).body[0].body if isinstance(n,ast.Assign)
                 and n.targets[0].id=='plate_id')
        if dst not in mapping.values() or any(sid not in mapping.values() or sid==dst for sid in goals):
            raise ValueError('Unbound transfer')
        with self.store.edit(key,lease=lease) as (_,parent):
            book=recovery_book(parent,self.kernel.world.episode)
            book.setdefault('destinations',{}).update(dict.fromkeys(goals,dst))
        lines=source.splitlines(True)
        outcomes=[]
        # A temporary contact collision must not permanently discard an
        # unattempted object. Revisit it once, after an independent transfer.
        # Do the nearest row first, before drift leaves too little reach.
        # Break ties by policy order and keep long tools ahead of compact items.
        views={sid:self.kernel.world.measurement(sid) for sid in goals}
        nearest=min(view['center_m'][0] for view in views.values() if view)
        def priority(sid):
            view=views[sid]
            if not view:return 3
            length,width=view['extent_m'][:2]
            if view['center_m'][0]-nearest<width and length>2*width:return 0
            return 1 if length>2*width else 2
        queue=sorted(goals,key=priority)
        deferred={}
        attempted_again=set()
        reserved=set(goals)
        while queue or set(deferred)-attempted_again:
            row=self.store.read(key)
            book=row['grasp_recovery']
            # Return to deferred work as soon as the scene has changed, while
            # the target is still within reach. Never reset its attempt ledger.
            sid=next((k for k,prior in deferred.items() if k not in attempted_again
                      and set(book['completed'])-prior),None)
            if sid is None:
                if not queue:break
                sid=queue.pop(0)
            if sid in deferred:
                attempted_again.add(sid)
                if not retry_unattempted(book,sid,deferred[sid]):
                    with self.store.edit(key,lease=lease) as (db,parent):
                        if not revisit_no_candidate(parent['grasp_recovery'],sid,deferred[sid]):continue
                        self.store.event(db,key,'recovery.scene_reopened',dict(target=sid))
            if time.time()>=row['deadline'] or self.kernel.world._ended:break
            w=self.kernel.world
            live=w.measurement(sid)
            initial=views.get(sid)
            plate=w.measurement(dst)
            on_plate=live and plate and all(abs(live['center_m'][j]-plate['center_m'][j])<
                     plate['extent_m'][j]/2 for j in range(2))
            if (sid not in deferred and not book['attempts'].get(sid) and sid not in book['completed']
                    and sid not in book['blocked'] and initial and
                    (not live or on_plate or live['center_m'][2]>initial['center_m'][2]+initial['extent_m'][2])):
                other=replacement_target(w,initial,reserved)
                if not other and initial.get('region'):
                    # The old label may now follow a *different* carried item.
                    # Re-observe the untouched slot once in the current frame.
                    frame=(await call('robot.snapshot'))['artifact_id']
                    hit=await call('perception.locate',before=frame,target=initial['region'],backend='grabcut')
                    if hit.get('status')=='PASS':
                        now=w.measurement(hit['instance_id'])
                        if now and now['observation_id']==frame and same_slot(now,initial,reserved-{sid}):
                            other=now['canonical_object_id']
                if other and not book['attempts'].get(other) and other not in book['blocked'] and other not in book['completed']:
                    with self.store.edit(key,lease=lease) as (db,parent):
                        parent['grasp_recovery']['destinations'][other]=dst
                        self.store.event(db,key,'file_policy.rebound',dict(original=sid,target=other,step=w.latest_device_step))
                    reserved.add(other)
                    sid=other
                elif on_plate:
                    # Never pick a previously placed neighbour after an ID swap.
                    deferred.setdefault(sid,set(book['completed']))
                    continue
            lines[ids.lineno-1]='    sources = ['+repr(sid)+']\n'
            current=''.join(lines[:ids.lineno]+lines[ids.end_lineno:])
            index=len(outcomes)+1
            (self.folder/f'target-{index}.py').write_text(current)
            feedback=await self.execute(row,lease,dict(source=current))
            save(self.folder/f'feedback-{index}.json',feedback)
            # The old segment was rejected before dispatch. Only a Kernel-checked
            # suffix for the still-current grip can resume it, once.
            w=self.kernel.world
            grip=self.kernel.effects.grip_operation(key,'ladder')
            held=w.retention(key,grip) if grip else None
            revision=(held or {}).get('carry_revision')
            if (revision and held['subject']==sid and revision['grip']==grip
                    and revision['frame']==w.robot['artifact_id'] and held['status']!='FAIL'):
                plan=next(o['result'] for o in self.history(key) if o['id']==revision['plan'])
                route=next(p for p in [plan['operation_plan'],*plan.get('alternatives',[])]
                           if p['candidate_id']==revision['candidate'])
                checked=dict(revision['path'],open_steps=route['open_steps'])
                suffix=resume_transfer(current,sid,revision['plan'],checked)
                (self.folder/f'carry-{index}.py').write_text(suffix)
                await self.execute(self.store.read(key),lease,dict(source=suffix))
            # Let the native ACB finish its bounded reset / replacement / pickup.
            # Resume at transport only for a verified replacement of this target.
            while True:
                row=self.store.read(key)
                active=row.get('grasp_recovery',{}).get('active')
                if not active or active['target']!=sid or self.kernel.world._ended:break
                if time.time()>=row['deadline']:break
                await self._recover(row,lease)
                row=self.store.read(key)
                book=row['grasp_recovery']
                if row['status']=='FAILED':return
                if book['active']:continue
                if (book['failures'][active['grip']].get('outcome')=='retry_verified'
                        and active.get('plan') and self.kernel.effects.grip_operation(key,'ladder')):
                    suffix=resume_transfer(current,sid,active['plan'])
                    (self.folder/f'resume-{index}-{row["graph_revision"]}.py').write_text(suffix)
                    await self.execute(row,lease,dict(source=suffix))
                    continue
                break
            graph=self.kernel.graphs[key]
            result=next((graph.cache[k] for k in graph.graph['returns'] if graph.states[k]=='SUCCEEDED'),{})
            outcomes.append(dict(target=sid,result=result,errors=graph.errors))
            save(self.folder/'policy-result.json',dict(attempted=len(outcomes),
                 done=[o['target'] for o in outcomes if o['target'] in o['result'].get('done',[])],steps=outcomes))
            print('Goal',index,sid,result.get('stage'),list(graph.errors),flush=True)
            w=self.kernel.world
            w.refresh()
            if (self.kernel.effects.grip_operation(key,'ladder') or w.pending_plate_retreat(key)
                or w.error or w.robot.get('gripper_opening',0)<.95 or self.kernel.scheduler.resources.quarantined
                or 'UNKNOWN' in graph.states.values() or graph.evidence_wait
                or self.store.read(key).get('grasp_recovery',{}).get('active')):break
            if any(e.get('code') not in ('pose_precondition','missing_current_measurement','execution_no_progress',
                                         'perception_blocked','scene_changed_since_observation') for e in graph.errors.values()):break
            book=self.store.read(key)['grasp_recovery']
            if sid not in deferred and (book['blocked'].get(sid)=='no_legal_candidate'
                    or not book['attempts'].get(sid) and sid not in book['blocked']):
                deferred[sid]=set(book['completed'])
        with self.store.edit(key,lease=lease) as (db,current):
            current.update(status='PAUSED',desired='PAUSED',agent_phase='FILE_POLICY_FINISHED')
            self.store.event(db,key,'file_policy.finished',{'graph_revision':current['graph_revision']})


def prepare(folder,source,check=False):
    runtime=initialize(folder/'runtime')
    shutil.copyfile(CFG,runtime/'config/agentic.toml')
    for name in ('.venv','client','runtime'):
        (runtime/name).symlink_to((BASE/'M/runtime'/name).resolve())
    (folder/'src').mkdir()
    (folder/'src/Ultron').symlink_to(SRC)
    (folder/'runs').mkdir()
    for name in ('start_device.py','ladder_device.py'):
        shutil.copyfile(SRC/'deploy'/name,folder/name)
    for item in [SECRET,BASE/'tools/collect-views.py',Path('/root/1_ladder_sota/scripts/gpt_qwen/experiment.py'),Path('/opt/conda/bin/python')]:
        if not item.is_file():raise FileNotFoundError(item)
    if not check:(runtime/'config/secrets.env').symlink_to(SECRET)
    cfg=Config(runtime)
    if cfg.robot['backend']!='ladder' or cfg.kernel['episode_token_cap']!=1000000 or cfg.vision['grasp_seed']!=17:
        raise ValueError('Wrong B05 configuration')
    if len(str(runtime/'var/run/ladder-device.sock').encode())>=108:raise ValueError('Socket path too long')
    k=Kernel(cfg)
    if k.world is None:raise ValueError('SWS disabled')
    if source is not None:
        agent=FilePolicy(k.acbs)
        agent.folder,agent.source=folder,source
        k.acbs.agent=agent
        graph=TaskGraph(compile_graph(source,k.catalog.describe(),()))
        for n in graph.nodes.values():
            if n['kind']=='call':k.scheduler.permissions.check(k.catalog.get(n['capability_id']))
        (folder/'input-policy.py').write_text(source)
        print('Native compile OK:',len(graph.nodes),'nodes',flush=True)
    return k


def collect(folder,ep,key,code):
    path=BASE/'tools/collect-views.py'
    spec=importlib.util.spec_from_file_location('b05_collect',path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    summary=dict(task='all10_plate',layout=21,agent=dict(acb_id=key),device_exit_code=code)
    if ep:
        summary['episode']=str(ep)
        videos=list(ep.glob('rec/*/main.mp4'))
        if (ep/'results.yaml').is_file() and len(videos)==1:
            summary['benchmark']=dict(results=str(ep/'results.yaml'),video=str(videos[0]))
            (folder/'video.mp4').symlink_to(videos[0])
    try:mod.summarize_trace(folder,folder,summary)
    except Exception as exc:summary['trace_error']=str(exc)
    save(folder/'evaluation.json',summary)
    return summary.get('official')


async def run(folder,source):
    k=prepare(folder,source)
    status=dict(run=folder.name,mode='file' if source is not None else 'agent',pid=os.getpid(),started=time.time())
    def update(stage,**info):
        status.update(stage=stage,**info)
        save(folder/'status.json',status)
        print(stage,info,flush=True)
    proc=ep=key=job=None
    update('starting')
    link=HERE/('latest.'+folder.name)
    link.symlink_to(folder)
    link.replace(HERE/'latest')
    try:
        await k.start()
        with (folder/'launcher.log').open('w') as log:
            proc=await asyncio.create_subprocess_exec('/opt/conda/bin/python','-u',str(folder/'start_device.py'),
                     '--task','all10_plate','--layout','21',cwd=folder,stdout=log,stderr=asyncio.subprocess.STDOUT,
                     start_new_session=True)
        start=time.monotonic()
        while not (ep and (ep/'ready').is_file()):
            if proc.returncode is not None or time.monotonic()-start>360:
                raise RuntimeError('Device startup failed. Check launcher.log and sim.log')
            await asyncio.sleep(.3)
            current=folder/'runs/current'
            if current.exists() and current.read_text().strip():ep=Path(current.read_text().strip())
        goal=(ep/'instruction.txt').read_text().strip()
        if goal!=scene['task']:raise RuntimeError('Unexpected B05 task instruction')
        row=await k.acbs.dispatch('acb_create',dict(goal=goal,conversation_id='b05-'+uuid.uuid4().hex))
        key=row['acb_id']
        job=k.acbs.jobs[key]
        update('running',acb=key,episode=ep.name)
        progress=asyncio.create_task(telemetry(k,folder,key))
        try:
            while not job.done():
                if proc.returncode is not None or time.time()>row['deadline']+5:
                    raise RuntimeError('Device ended or task deadline reached')
                await asyncio.wait([job],timeout=1)
            await job
        finally:
            progress.cancel()
            await asyncio.gather(progress,return_exceptions=True)
            try:sample(k,folder,key)
            except Exception as exc:print('Telemetry:',exc,flush=True)
        row=k.acbs.store.read(key)
        update('collecting',acb_state=row['status'],error=row.get('error'),spent=row.get('spent'))
    except BaseException as exc:
        update('error',error=str(exc) or type(exc).__name__)
        raise
    finally:
        if job and not job.done():
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)
        if ep:(ep/'finish').touch()
        try:
            if proc and proc.returncode is None:
                try:await asyncio.wait_for(proc.wait(),1200 if ep else 1)
                except asyncio.TimeoutError:
                    proc.send_signal(signal.SIGINT)
                    await asyncio.wait_for(proc.wait(),55)
        finally:
            await k.stop()
            official=collect(folder,ep,key,proc.returncode if proc else None)
            update('finished' if status['stage']!='error' and official else 'error',official=official,finished=time.time())


def sample(k,folder,key):
    graph=k.graphs.get(key)
    ops=[o for o in k.scheduler.operations.values() if o.task_id==key]
    calls=[]
    tokens=places=holds=0
    for o in ops:
        res=o.result if isinstance(o.result,dict) else {}
        if o.capability=='evidence.verify' and res.get('status')=='PASS':
            if res.get('effect')=='supported_by':places+=1
            if res.get('effect')=='payload_held':holds+=1
        if o.capability=='llm.chat':tokens+=(res.get('usage') or {}).get('total_tokens',0) or 0
        n=graph.nodes.get(o.source_node,{}) if graph and (o.owner or {}).get('graph_revision')==graph.revision else {}
        line=(n.get('source_location') or [None])[0]
        calls.append(dict(name=o.capability,state=o.state,node=o.source_node,line=line,at=o.started_at or o.created_at,
                          detail=str((o.error or {}).get('code') or res.get('reason') or res.get('termination_reason') or '')[:120],
                          status=res.get('status'),reached=res.get('target_reached')))
    save(folder/'live.json',dict(ops=calls[-12:],holds=holds,places=places,tokens=tokens,model=sum(x['name']=='llm.chat' for x in calls),
        revision=graph.revision if graph else 0, perception=k.world.latest_perception_step,
        errors=[str(err.get('code','')) for err in graph.errors.values()][:3] if graph else []))


async def telemetry(k,folder,key):
    while True:
        try:sample(k,folder,key)
        except Exception as exc:print('Telemetry:',exc,flush=True)
        await asyncio.sleep(.5)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('policy',type=Path,nargs='?')
    parser.add_argument('--agent',action='store_true',help='let the planner generate policies instead of using a file')
    parser.add_argument('--check',action='store_true',help='offline preflight only')
    a=parser.parse_args()
    if bool(a.policy)==a.agent:parser.error('Choose a Policy file OR --agent')
    source=a.policy.read_text(encoding='utf-8-sig') if a.policy else None
    if a.check:
        with tempfile.TemporaryDirectory() as d:prepare(Path(d),source,True)
        print('B05 configuration OK. No simulator or model started.')
        return
    import fcntl
    LIVE.mkdir(exist_ok=True)
    with (LIVE/'b05.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        folder=LIVE/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
        folder.mkdir()
        print('Run folder:',folder,flush=True)
        asyncio.run(run(folder,source))


if __name__=='__main__':main()
