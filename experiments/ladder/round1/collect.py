"""Collect official scorer output and native receipts from one finished episode."""
import sys,json,zipfile,re,statistics
from pathlib import Path
from collections import Counter
case,src,out=map(Path,sys.argv[1:4]);label=sys.argv[4]
sys.path.insert(0,str(src/'agentic/adapters'))
from control_cost import move_steps,interpolation_steps
from math import dist,acos
c=json.loads((case/'completed.json').read_text())
ep=Path(c['episode'])
run=case/'runs/evaluations'/c['attempt']
trace=json.loads((run/'trace.json').read_bytes())
ops=trace['operations']
ledger=[json.loads(s) for s in (ep/'device.jsonl').read_text().splitlines()]
tcp=[json.loads(s) for s in (ep/'tcp.jsonl').read_text().splitlines()] if (ep/'tcp.jsonl').exists() else []
by_step={r['before']:r for r in ledger if r['op']=='move_tip' and r.get('result')}
settle=[];costs=[]
for motion in tcp:
    points=motion['samples']; first=points[0];r=by_step.get(first['step'])
    if not r or 'orientation_xyzw' not in r['args']:continue
    a=r['args'];pos=first['position_m'];q=first['orientation_xyzw']
    ctrl={'max_step_m':.04,'settle_estimate':int(statistics.median(settle[-16:])) if settle else 2}
    pre,fit=move_steps(pos,a['position_m'],q,a['orientation_xyzw'],a.get('speed_scale',1.),ctrl)
    count=interpolation_steps(dist(pos,a['position_m']),2*acos(min(1,abs(sum(i*j for i,j in zip(q,a['orientation_xyzw']))))),a.get('speed_scale',1.),ctrl['max_step_m'])
    actual=r['after']-r['before'];settle.append(max(0,actual-min(40,count)))
    costs.append(dict(before=r['before'],predicted=pre,actual=actual,error=pre-actual))
bypayload=[]
for o in ops:
    v=o.get('result') or {}
    if o['capability']=='evidence.verify':
        bypayload.append({**{k:v.get(k) for k in ('status','reason','effect','target','method','source_operation_ids','grasp_attempt')},'operation':o['id']})
meta=Path(c['benchmark']['episode_metadata'])
steps=int(re.search(r'^num_steps: (\d+)',meta.read_text(),re.M)[1])
estimates=[dict(operation=o['id'],source=o['params'].get('instance_id'),feedback=o['params'].get('recovery_from'),status=(o.get('result') or {}).get('status'),reason=(o.get('result') or {}).get('reason'),budget=(o.get('result') or {}).get('step_budget')) for o in ops if o['capability']=='grasp.plan']
closed=sum(r['op']=='set_gripper' and r['args'].get('opening')==0 for r in ledger)
data=dict(version=label,task=c['task'],layout=c['layout'],acb=c['agent']['state'],error=(c['agent'].get('error') or {}).get('code'),official=c['official'],official_steps=steps,last_acknowledged_step=max((r['after'] for r in ledger),default=0),close_commands=closed,agent_wall_s=c['agent_wall_s'],episode_wall_s=c['episode_wall_s'],metrics=c['metrics'],cost_comparison=costs,verified_effects=bypayload,plan_estimates=estimates,spent=trace['acb'].get('spent'),budget=trace['acb'].get('budget'),capabilities=dict(Counter(o['capability'] for o in ops)))
out.mkdir(parents=True,exist_ok=True)
(out/(label+'.json')).write_text(json.dumps(data,indent=2))
with zipfile.ZipFile(out/(label+'.zip'),'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
    for p in [case/'completed.json',ep/'device.jsonl',ep/'tcp.jsonl',ep/'episode_log.yaml',ep/'results.yaml',meta,meta.parent/'main.mp4',*run.glob('policy-*.py'),*run.glob('dag-*.json'),run/'trace.json',run/'evaluation.json']:
        if p.exists():z.write(p,p.relative_to(case))
    photos=case/'runtime/var/data/photos'
    for p in photos.rglob('*'):
        if p.is_file() and not p.is_symlink() and p.suffix in ('.png','.jpg','.npy','.npz','.json'):z.write(p,p.relative_to(case))
print(label,data['official'],data['last_acknowledged_step'],steps,c['agent']['state'])
