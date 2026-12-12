import json,sys,sqlite3
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from agentic.kernel.services.physical_evidence import binding_for
case=Path(sys.argv[2]);db=sqlite3.connect(case/'runtime/var/data/acb/control.sqlite3')
ops=[json.loads(x) for x, in db.execute('select body from native_operations order by rowid')]
data=[]
for o in ops:
 v=o.get('result') or {}
 if o['capability']!='evidence.verify' or v.get('effect')!='payload_held':continue
 if len(v.get('target',''))!=32:continue
 target=v['target']
 b=binding_for([q for q in ops if q.get('finished_at') and q['finished_at']<=o['started_at']],target)
 data.append(dict(operation=o['id'],original_target=target,original_reason=v['reason'],original_verdict=v['status'],resolved_name=b[1]['name'] if b else None,owned_anchor=b[1]['source_operation_id'] if b else None,bounds=b[1]['bounds'] if b else None))
Path(sys.argv[3]).write_text(json.dumps(data,indent=2));print([(v['resolved_name'],v['original_verdict']) for v in data])
