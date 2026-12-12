import json,sys
from pathlib import Path
src,case=map(Path,sys.argv[1:3]);sys.path[:0]=[str(src),str(src/'agentic/adapters')]
from instance_geometry import associate_region
from rgbd_evidence import load_frame
from agentic.kernel.services.physical_evidence import recovery_feedback,transport_receipts
ops=json.loads(next(case.glob('runs/evaluations/*/trace.json')).read_bytes())['operations']; store=case/'runtime/var/data/photos'; rows=[]; seen=[]
for p in ops:
 v=p.get('result') or {}
 if p['capability']=='perception.locate' and v.get('instance_id'):
  frame=v['observation_id']; photo=next(o for o in ops if o['capability']=='robot.snapshot' and (o.get('result') or {}).get('artifact_id')==frame)
  tracks=[dict(q['result'],carry=transport_receipts(ops,q,photo['started_at'])) for q in reversed(seen)]
  img,xyz=load_frame(store/frame)
  orig=v['object_id']
  try:
   info=associate_region(store,dict(v),tracks,img,xyz,load_frame)
   v['object_id']=info['object_id'];seen.append(p)
   rows.append(dict(name=v['name'],frame=frame,original=orig,current=v['object_id'],source=info.get('source_instance_id')))
  except ValueError as e: rows.append(dict(name=v['name'],status='UNKNOWN',reason=str(e)))
 if p['capability']=='grasp.plan' and p['params'].get('recovery_from'):
  a=p['params'];photo=next(o for o in ops if o['capability']=='robot.snapshot' and (o.get('result') or {}).get('artifact_id')==a['before'])
  fb=recovery_feedback(ops[:ops.index(p)],a['recovery_from'],a['instance_id'],photo['started_at'],observation_id=a['before'])
  rows.append(dict(operation=p['id'],prior=v.get('reason'),feedback=fb))
Path(sys.argv[3]).write_text(json.dumps(rows,indent=2))
print([(r.get('name'),r.get('original')!=r.get('current'),(r.get('feedback') or {}).get('reason'),r.get('reason')) for r in rows])
