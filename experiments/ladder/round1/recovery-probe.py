import json,sys
from pathlib import Path
src,case=map(Path,sys.argv[1:3])
sys.path.insert(0,str(src))
from agentic.kernel.services.physical_evidence import recovery_feedback,unsuccessful_grasps
ops=json.loads(next((case/'runs/evaluations').glob('*/trace.json')).read_bytes())['operations']
for i,o in enumerate(ops):
 if o['capability']!='grasp.plan' or not o['params'].get('recovery_from'):continue
 p=o['params']; frame=next(a for a in ops if a['capability']=='robot.snapshot' and (a.get('result') or {}).get('artifact_id')==p['before'])
 prev=next(a for a in ops if a['id']==p['recovery_from'])
 hist=ops[:i]
 fb=recovery_feedback(hist,prev['id'],p['instance_id'],frame['started_at'])
 intervening=[(a['capability'],a.get('result',{}).get('target_opening')) for a in hist if a['kind']=='command' and prev['finished_at']<(a.get('started_at') or 0)<=frame['started_at']]
 later=[a for a in ops[i+1:] if a['capability']=='grasp.plan' and (a.get('result') or {}).get('status')=='PASS']
 print(json.dumps({'prior':o['result'].get('reason'),'fresh_result':fb,'intervening':intervening,'snapshot_operation':frame['id'],'stable_object':(fb.get('rejected') or [{}])[0].get('object_id'),'later_same_frame_plans':[a['id'] for a in later if a['params'].get('before')==p['before']]}))
