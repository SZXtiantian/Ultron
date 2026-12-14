"""Read-only world_history replay. Never start a robot, streaming consumer or Policy."""
import argparse
import asyncio
import collections
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
from types import SimpleNamespace
from uuid import uuid4

from agentic.adapters.llm.images import provider_messages
from agentic.config import Config, initialize
from agentic.execution.acb.verification import VerificationDaemon
from agentic.kernel.runtime import Kernel

CASES=[('umb14','B02',72),('umb14','B02',152),('udgv14','B02',96),('umb14','B04',32),
       ('umb14','B05',38),('umb14','B05',111),('umb14','B05',176)]
def save(p,data):
    p.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf8')


class Scripted:
    """Synthetic verdicts solely to exercise failure delivery and UNKNOWN scheduling."""
    def __init__(self,kernel,negative):
        self.kernel=kernel
        self.requests={}
        self.negative=negative

    def start(self,messages,session,**options):
        content=messages[1]['content']
        ids={item['artifact_id'] for item in content[1:]}
        assert self.kernel.world.verification_images(options['owner'],ids)
        assert len(provider_messages(self.kernel.config.root,messages)[1]['content'])==1+len(ids)
        key=uuid4().hex
        step=json.loads(content[0]['text'])['frames'][-1]['step']
        async def infer():
            await asyncio.sleep(0)
            value=dict(status='FAIL' if self.negative else 'UNKNOWN',
                event='grasp_failed' if self.negative else None,reason='Scripted transport test only',
                evidence_steps=[step])
            self.requests[key].update(state='succeeded',finished_at=time.time(),
                result=dict(content=json.dumps(value),finish_reason='stop'))
        self.requests[key]=dict(job=asyncio.create_task(infer()),started_at=time.time())
        return dict(id=key)

    def cancel(self,key):
        self.requests[key]['job'].cancel()


async def replay(args,run,case,limit):
    label=f'{run}-{case}-{limit}'
    source=next((args.archive/run/case/'cases/learned').iterdir())/'runtime'
    dest=args.out/label
    dest.mkdir(parents=True,exist_ok=False)
    data=source/'var/data'
    db=sqlite3.connect('file:'+str(data/'acb/control.sqlite3')+'?mode=ro',uri=True)
    cutoff=db.execute("SELECT state_version FROM world_history WHERE entity='operation' AND control_step=? "
        "AND json_extract(state_after,'$.name')='robot.move_tip' AND json_extract(state_after,'$.state')='succeeded' "
        "ORDER BY rowid LIMIT 1",(limit,)).fetchone()[0]
    # Include delayed stream results for existing frames. Do not consume old verification verdicts.
    rows=db.execute('SELECT * FROM world_history WHERE control_step<=? ORDER BY rowid',(limit,)).fetchall()
    binding=next(json.loads(r[7]) for r in reversed(rows) if r[2]<=cutoff and r[3]=='binding' and 'grip_operation' in json.loads(r[7]))
    plan=binding['plan_operation']
    begin=next(r[2] for r in rows if r[3]=='binding' and r[8]==plan)
    token=binding['owner_acb']
    archived=json.loads(db.execute('SELECT body FROM parents WHERE id=?',(token,)).fetchone()[0])
    ops={key:json.loads(body) for key,body in db.execute("SELECT id,body FROM native_operations WHERE acb=?",(token,))}
    grip=ops[binding['grip_operation']]
    owner=grip['owner']
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp)/'runtime'
        shutil.copytree(source/'config',root/'config')
        k=Kernel(Config(initialize(root)))
        store=k.acbs.store
        w=k.world
        (root/'var/data/photos').symlink_to((data/'photos').resolve(),target_is_directory=True)
        # Isolated, explicitly marked replay lease and ledger. No historic task writes or inherited verdicts.
        now=time.time()
        row={key:archived[key] for key in ('acb_id','conversation_id','budget','attempt_id','agent_epoch','revision')}
        row.update(status='RUNNING',desired='RUNNING',owner='offline_replay',deadline=now+150,lease_until=now+150,
            agent_turn=owner.get('agent_turn_id',0),graph_revision=owner.get('graph_revision') or 0,
            policy_revision=owner.get('policy_revision') or 0,goal_generation=owner.get('goal_generation',0),
            operation_refs=[],model_reservations={},spent={key:0 for key in row['budget'] if key!='seconds'})
        assert (row['attempt_id'],row['agent_epoch'])==(owner['attempt_id'],owner['agent_epoch'])
        with store.transaction() as con:
            con.execute('INSERT INTO parents VALUES(?,?,?,?,?,?)',(token,row['conversation_id'],'offline-replay',
                'offline-replay',row['revision'],json.dumps(row)))
            con.executemany('INSERT INTO world_history VALUES(?,?,?,?,?,?,?,?,?,?)',[r for r in rows if r[2]<begin])
            for r in db.execute('SELECT * FROM native_artifacts WHERE acb=?',(token,)):
                if r[1] in ops and (ops[r[1]].get('finished_at') or float('inf'))<=grip['started_at']:
                    con.execute('INSERT INTO native_artifacts VALUES(?,?,?,?)',r)
        w.reset(rows[0][0])
        lease=row['attempt_id'],row['agent_epoch']
        daemon=VerificationDaemon(k,row,lease)
        if not args.real:daemon.models=Scripted(k,case=='B05')
        await daemon.start()
        groups=collections.defaultdict(list)
        for rec in rows:
            if rec[2]>=begin:groups[rec[2]].append(rec)
        try:
            for version,group in groups.items():
                step=group[0][1]
                delayed=version>cutoff
                if delayed and not any(r[3]=='stream' for r in group):continue
                changes=[]
                notice=None
                for r in group:
                    _,_,_,kind,key,art,_,body,oid,_=r
                    item=json.loads(body)
                    if kind=='robot':
                        w.frames[step]=item
                    elif kind=='binding':key=oid
                    elif kind=='resource':key=item['handle']
                    elif kind=='stream':w.session_id=item['session_id']
                    elif kind=='object':
                        key=item['object_id']
                        if item.get('track_id') is not None:w.registry[w.episode,item['session_id'],item['track_id']]=key
                        if item.get('association'):
                            a=item['association']
                            w.object_aliases[a['alias_id']]=w.canonical(a['canonical_id'])
                    elif kind=='operation' and oid in ops:
                        o=ops[oid].copy()
                        if o['capability'] not in ('grasp.plan','robot.move_tip','robot.set_gripper'):continue
                        if item['state']=='running':
                            o.update(state='running',result=None,finished_at=None,error=None)
                        elif o['state']!=item['state']:raise ValueError('operation state mismatch')
                        with store.transaction() as con:
                            con.execute('INSERT OR REPLACE INTO native_operations VALUES(?,?,?)',(oid,token,json.dumps(o)))
                            if o['capability']=='robot.set_gripper':
                                con.execute('INSERT OR REPLACE INTO native_inputs VALUES(?,?)',
                                    db.execute('SELECT * FROM native_inputs WHERE id=?',(oid,)).fetchone())
                        notice=SimpleNamespace(**o)
                    elif kind=='relation':continue
                    changes.append((kind,key,item))
                if changes:
                    w.commit(step,changes,group[0][8])
                    if any(x[0]=='robot' for x in changes):w.latest_device_step=step
                    if any(x[0]=='stream' for x in changes):w.latest_perception_step=step
                if notice:w.operation_notice(notice)
                await asyncio.sleep(0)
            await asyncio.sleep(0)
            await daemon.measurements.join()
            # Flush only evidence already sent through SWS. No simulated after-frames.
            while daemon.job or daemon.timer:
                if daemon.job:
                    await asyncio.shield(daemon.job)
                else:
                    await asyncio.sleep(max(0,daemon.timer.when()-asyncio.get_running_loop().time()))
                await asyncio.sleep(0)
            c=daemon.current
            assert c and c.grip_operation_id==grip['id'] and c.grasp_candidate_id==binding['candidate']
            assert w.latest_device_step==limit and c.latest_device_step==limit
            assert not any(o.kind=='command' for o in k.scheduler.operations.values())
            assert c.model_call_count>0
            if not args.real and case=='B05':assert c.failure_event
        finally:
            await daemon.stop()
            await k.scheduler.shutdown()
            db.close()
            for filename in ['verification-events.jsonl','verification-requests.jsonl','models.jsonl']:
                if (root/'var/log'/filename).exists():shutil.copy2(root/'var/log'/filename,dest/filename)
        requests=[json.loads(l) for l in (dest/'verification-requests.jsonl').read_text().splitlines()]
        assert all(not r.get('service_error') for r in requests) or args.real,requests[0].get('model_reason')
        events=store.events(token,limit=1000)['events']
        save(dest/'journal.json',events)
        images={}
        for ix,req in enumerate(requests):
            assert req['current_request_step']<=limit
            if 'input' not in req:continue
            frames=req['input']['frames']
            assert [f['step'] for f in frames]==sorted(set(f['step'] for f in frames))
            assert max(f['step'] for f in frames)==req['current_request_step']
            for f in frames:
                photo=data/'photos'/f['artifact_id']/'frame.jpg'
                name=f"{f['step']:03d}-{f['artifact_id']}.jpg"
                shutil.copy2(photo,dest/name)
                images[f['artifact_id']]=dict(file=name,sha256=hashlib.sha256(photo.read_bytes()).hexdigest())
        save(dest/'images.json',images)
        saved=store.read(token)
        assert not any(r['state']=='reserved' for r in saved['model_reservations'].values())
        result=dict(archive=label,mode='real' if args.real else 'fake',model=k.config.llm.get('model') if args.real else 'scripted',
            binding=c.binding(),through_step=limit,control_calls=0,close_step=c.window.close['step'],
            first_pose_step=c.window.before['step'],requests=[dict(step=r['current_request_step'],status=r['model_status'],
            reason=r['model_reason'],service_error=r.get('service_error',False),steps=r['evidence_steps'],
            trigger=r['trigger_reasons'],discarded=r['discarded'],usage=r['token_usage']) for r in requests],
            final_depth=c.window.depth[limit].result() if limit in c.window.depth else None,spent=saved['spent'],reservations=saved['model_reservations'])
        save(dest/'result.json',result)
        print(label,[(r['step'],r['status'],r['reason'][:80]) for r in result['requests']],saved['spent']['tokens'],flush=True)
        return result


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--archive',type=Path,default=Path('/tmp'))
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--real',action='store_true')
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    results=[]
    for run,case,end in CASES:
        results.append(await replay(args,run,case,end))
        save(args.out/'results.json',results)

if __name__=='__main__':
    os.umask(0o077)
    asyncio.run(main())

