import sys,json,sqlite3
from pathlib import Path
src,case,out=map(Path,sys.argv[1:4]);sys.path[:0]=[str(src),str(src/'agentic/adapters')]
from agentic.kernel.services.physical_evidence import retention_binding,recovery_feedback,measured_attempt
from instance_geometry import confirm_recovery_pose
d=sqlite3.connect(case/'runtime/var/data/acb/control.sqlite3')
ops=[json.loads(v) for v, in d.execute('select body from native_operations order by rowid')]
rows=[]
for i,o in enumerate(ops):
 v=o.get('result') or {}
 if o['capability']!='evidence.verify' or v.get('effect')!='payload_held':continue
 a=json.loads(d.execute('select body from native_inputs where id=?',(o['id'],)).fetchone()[0])
 g=(v.get('grasp_attempt') or {}).get('close_operation') or a.get('grip_operation_id')
 grip=next((x for x in ops[:i] if x['id']==g),None)
 if not grip:continue
 b=retention_binding(ops[:i],grip,a.get('target') or a.get('instance_id'),a.get('before_artifact_id'),a.get('binding_operation_id'),a.get('instance_id'))
 row=dict(verification=o['id'],prior=v.get('reason'),resolved=b[1].get('object_id') if b else None,expected=(v.get('grasp_attempt') or {}).get('object_id'),remaining=(measured_attempt(ops[:i],g) or {}).get('recovery_costs'))
 if v['status']=='FAIL':
  later=next((q for q in ops[i+1:] if q['capability']=='grasp.plan' and q.get('finished_at')),None)
  if later:
   args=json.loads(d.execute('select body from native_inputs where id=?',(later['id'],)).fetchone()[0])
   f=next(x for x in ops if x['capability']=='robot.snapshot' and (x.get('result') or {}).get('artifact_id')==args['before'])
   fb=recovery_feedback(ops[:ops.index(later)],o['id'],args['instance_id'],f['started_at'],observation_id=args['before'])
   row['feedback']=fb['reason']
   if fb.get('measured_recovery_pose'):
    stamp=json.loads((case/'runtime/var/data/photos'/args['before']/'metadata.json').read_bytes())
    try:confirm_recovery_pose(stamp,fb['measured_recovery_pose']);row['pose_confirmed']=True
    except ValueError:row['pose_confirmed']=False
 rows.append(row)
out.write_text(json.dumps(rows,indent=2))
print([(r['prior'][:20],r['resolved']==r['expected'] and bool(r['resolved']),r.get('feedback'),r.get('pose_confirmed')) for r in rows])
