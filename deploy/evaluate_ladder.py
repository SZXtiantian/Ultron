"""Run one native agent episode and preserve the original LADDER score independently."""
import argparse
import hashlib
import sqlite3
import json
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid



def wait_until(predicate, process, seconds):
    deadline=time.monotonic()+seconds
    while not predicate():
        if process.poll() is not None or time.monotonic()>=deadline:
            raise RuntimeError('Device exited or timed out before becoming ready')
        time.sleep(.25)


def summarize_trace(root,output,summary):
    from contextlib import closing
    import re
    if summary.get('benchmark'):
        lines=Path(summary['benchmark']['results']).read_text().splitlines()
        task=summary['task']+'-v0'
        score={}
        robot=env=None
        for line in lines:
            if line and not line.startswith(' '):
                robot=line.rstrip(':')
            elif line.startswith('  ') and not line.startswith('   '):
                env=line.strip().rstrip(':')
            elif robot=='widowx' and env==task:
                m=re.fullmatch(r'    (success|goal_progress|goal_progress_best):\s*([0-9]+/[0-9]+)\s*',line)
                if m:score[m.group(1)]=m.group(2)
        summary['official']={k:score[k] for k in ('success','goal_progress','goal_progress_best')}
    key=(summary.get('agent') or {}).get('acb_id')
    if not key:return
    with closing(sqlite3.connect(root/'runtime/var/data/acb/control.sqlite3')) as db:
        db.execute('BEGIN')
        row=json.loads(db.execute('SELECT body FROM parents WHERE id=?',(key,)).fetchone()[0])
        ops=[json.loads(r[0]) for r in db.execute('SELECT body FROM native_operations WHERE acb=? ORDER BY rowid',(key,))]
        for op in ops:
            data=db.execute('SELECT body FROM native_inputs WHERE id=?',(op['id'],)).fetchone()
            if data:op['params']=json.loads(data[0])
        events=[dict(sequence=i,event=e,time=t,payload=json.loads(v)) for i,e,t,v in db.execute(
                'SELECT seq,kind,stamp,payload FROM events WHERE parent=? ORDER BY seq',(key,))]
        artifacts=[json.loads(r[0]) for r in db.execute('SELECT body FROM native_artifacts WHERE acb=?',(key,))]
    (output/'trace.json').write_text(json.dumps(dict(acb=row,operations=ops,events=events,artifacts=artifacts),ensure_ascii=False,indent=2))
    models=[o for o in ops if o['capability']=='llm.chat']
    commits=[e['payload'] for e in events if e['event']=='graph.committed']
    adaptations=sum(len(o['result'].get('local_adaptations',[])) for o in ops if o['capability'].startswith('app.') and isinstance(o['result'],dict))
    summary['metrics']=dict(model_calls=sum(o['started_at'] is not None for o in models),
            model_queue_s=sum(o['queue_wait_s'] or 0 for o in models),model_service_s=sum(o['running_s'] or 0 for o in models),
            device_service_s=sum(o['running_s'] or 0 for o in ops if o['capability'].startswith('robot.')),
            confirmed_local_adaptations=adaptations,replans=max(0,len(commits)-1),
            failure_replans=sum(bool(c.get('prior_failed_nodes')) for c in commits),
            completed_reused=sum(len(c.get('completed_reused',[])) for c in commits),
            ready_inputs_reused=sum(len(c.get('ready_reused',[])) for c in commits),
            acb_elapsed_s=row['updated_at']-row['created_at'],graph_revisions=len(commits))
    summary['metrics'].update(verification_metrics(ops, events))
    for index, c in enumerate(commits, 1):
        (output/('policy-'+str(index)+'.py')).write_text(c['source'],encoding='utf-8')
        (output/f'dag-{index}.json').write_text(json.dumps(c['graph'],indent=2))
    digest=hashlib.sha256()
    source=root/'src/Ultron'
    for f in sorted((source/'agentic').rglob('*.py')):
        digest.update(f.relative_to(source).as_posix().encode())
        digest.update(f.read_bytes())
    summary['runtime_source_sha256']=digest.hexdigest()


def verification_metrics(operations, events):
    """Count actual dispatched inference separately from verifier API calls."""
    from collections import Counter
    by_id = {op['id']: op for op in operations}
    geometry = [op for op in operations if op['capability'] == 'perception.compare_instance'
                and op['started_at'] is not None]
    verified = [op for op in operations if op['capability'] == 'evidence.verify']
    counts = Counter()
    for op in verified:
        result = op['result'] or {}
        status = result.get('status') or {'yes':'PASS', 'no':'FAIL'}.get(result.get('verdict'), 'UNKNOWN')
        counts[status] += 1
    vision = []
    attachment_calls = 0
    for op in operations:
        if op['capability'] != 'llm.chat' or op['started_at'] is None:
            continue
        messages = op.get('params', {}).get('messages', [])
        if any(p.get('type') in ('image_artifact','image_url')
               for msg in messages if isinstance(msg.get('content'), list) for p in msg['content']):
            attachment_calls += 1
        causes = op['owner'].get('causal_operation_ids', [])
        if any(by_id.get(i, {}).get('capability') in ('evidence.bind_targets','evidence.verify') for i in causes):
            vision.append(op)
    return dict(cpu_perception_calls=len(geometry),
                cpu_perception_s=sum(op['running_s'] or 0 for op in geometry),
                evidence_vlm_calls=len(vision), evidence_vlm_s=sum(op['running_s'] or 0 for op in vision),
                model_calls_with_images=attachment_calls, verification_outcomes=dict(counts),
                evidence_refreshes=sum(e['event']=='evidence.refresh' for e in events))

def evaluate(root, task, layout):
    root=root.resolve(strict=True)
    key=uuid.uuid4().hex
    output=root/'runs/evaluations'/key
    output.mkdir(mode=0o700,parents=True)
    print(output,flush=True)
    binary=root/'runtime/bin/agentic'
    log=output/'launcher.log'
    summary=dict(task=task,layout=layout,attempt=key,state='starting',agent=None,benchmark=None)
    episode=None
    session=None
    episode_started=time.monotonic()
    with log.open('w') as stream:
        device=subprocess.Popen([sys.executable,'-u',str(root/'start_device.py'),'--task',task,'--layout',str(layout)],
                                cwd=root,stdout=stream,stderr=subprocess.STDOUT)
        try:
            wait_until(lambda: bool(log.read_text().splitlines()),device,360)
            candidate=Path(log.read_text().splitlines()[0]).resolve()
            if candidate.parent!=root/'runs' or not candidate.is_dir():
                raise RuntimeError('Launcher did not publish a new LADDER episode directory')
            episode=candidate
            summary['episode']=str(episode)
            wait_until(lambda:(episode/'ready').is_file(),device,240)
            instruction=(episode/'instruction.txt').read_text().strip()
            if not instruction:
                raise RuntimeError('Device did not publish its task instruction')
            summary['instruction']=instruction
            created=subprocess.run([binary,'--json','session','new',key],capture_output=True,check=True,text=True)
            session=json.loads(created.stdout)['id']
            with (output/'agent.json').open('w') as result,(output/'agent.log').open('w') as err:
                started=time.monotonic()
                agent=subprocess.run([binary,'--session',session,'--json','ask','--mode','task',instruction],
                                     stdout=result,stderr=err,timeout=1810)
            summary['agent_wall_s']=time.monotonic()-started
            payload=json.loads((output/'agent.json').read_text())
            summary['agent']={k:payload.get(k) for k in ('acb_id','state','ok','executed','error','acceptance')}
            summary['agent']['exit_code']=agent.returncode
        except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as error:
            summary['collection_error']=str(error)
            if session:
                try:
                    stopped=subprocess.run([binary,'--json','session','stop',session],capture_output=True,timeout=30)
                    summary['session_stop_exit_code']=stopped.returncode
                except (OSError,subprocess.TimeoutExpired) as stop_error:
                    summary['session_stop_error']=str(stop_error)
        finally:
            if episode:
                (episode/'finish').touch()
            try:
                device.wait(150 if episode else 1)
            except subprocess.TimeoutExpired:
                device.send_signal(signal.SIGINT)
                device.wait(50)
            if episode:
                result=episode/'results.yaml'
                meta=list((episode/'rec').glob('*/episode_meta.yaml'))
                if result.is_file() and len(meta)==1 and (meta[0].parent/'main.mp4').is_file():
                    summary['benchmark']={'results':str(result),'episode_metadata':str(meta[0]),
                                          'video':str(meta[0].parent/'main.mp4')}
            summary['device_exit_code']=device.returncode
            complete=(not summary.get('collection_error') and device.returncode==0 and summary['benchmark'] is not None)
            summary['state']='collected' if complete else 'collection_error'
            summary['episode_wall_s']=time.monotonic()-episode_started
            try:summarize_trace(root,output,summary)
            except (KeyError,ValueError,ImportError,OSError,sqlite3.Error) as exc:
                summary['trace_error']=str(exc)
            (output/'evaluation.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False))
    return complete


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path.cwd())
    parser.add_argument('--task',required=True,help='Registered LADDER composition task name')
    parser.add_argument('--layout',type=int,choices=range(24),required=True)
    args=parser.parse_args()
    sys.exit(0 if evaluate(args.root,args.task,args.layout) else 1)
