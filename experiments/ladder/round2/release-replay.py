import json,sys,tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,sys.argv[1])
from agentic.execution.acb.store import ControlStore
from agentic.kernel.effects import EffectState
from agentic.sdk.errors import AgenticError
trace=json.loads(next(Path(sys.argv[2]).glob('runs/evaluations/*/trace.json')).read_bytes())
commands=sorted(trace['operations'],key=lambda o:o.get('finished_at') or float('inf'))
by_id={o['id']:o for o in commands}
with tempfile.TemporaryDirectory() as tmp:
 effects=EffectState(ControlStore(Path(tmp)),lambda d:d)
 arm=SimpleNamespace(metadata={'physical_contract':{'device':'ladder','role':'cartesian','inspection_axis':2,'position_resolution_m':.005}})
 hand=SimpleNamespace(metadata={'physical_contract':{'device':'ladder','role':'aperture'}})
 case=None
 for command in commands:
  op=SimpleNamespace(task_id=command['task_id'],id=command['id'])
  params=command['params'];result=command.get('result') if isinstance(command.get('result'),dict) else {};cap=hand if command['capability']=='robot.set_gripper' else arm
  if command['capability']=='evidence.verify' and result.get('effect')=='payload_held':
   if result.get('status')=='PASS':
    grip=result['active_references']['grip_operation_id']
    photos=[by_id[k] for k in result['source_operation_ids'] if by_id[k]['capability']=='robot.snapshot']
    photo=max(photos,key=lambda x:x['started_at'])
    assert effects.confirm_retention(op.task_id,photo['id'],photo['started_at'],command['finished_at'],grip)
   continue
  if command['capability'] not in ('robot.move_tip','robot.set_gripper'):continue
  if command.get('state')=='succeeded' and result:
   effects.before(op,cap,params)
   with effects.store.transaction() as db:
    db.execute('INSERT INTO native_operations VALUES(?,?,?)',(op.id,op.task_id,json.dumps(command)))
   effects.after(op,cap,params,result)
   if result.get('release_scope')=='outstanding':
    case=dict(open_operation=op.id,command=params['opening'],measured=result['opening'],confirmed=result['target_reached'],receipt=result,denials=[])
   if case and result.get('release_scope')=='cleared':
    case['cleared_by']=op.id;break
  elif case and (command.get('error') or {}).get('code')=='precondition_unknown':
   try:effects.before(op,cap,params)
   except AgenticError as error:
    assert error.code=='precondition_unknown' and error.details.get('release_attempt',{}).get('operation_id')==case['open_operation']
    case['denials'].append(dict(operation=op.id,reason=error.to_dict()))
   else:raise AssertionError('guard stopped blocking an archived motion')
assert case and case.get('cleared_by') and len(case['denials'])==7
print(json.dumps(case,indent=2))
