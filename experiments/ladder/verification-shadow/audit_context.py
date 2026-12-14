"""Read-only projection of archived calls. No SDK evaluation, models or devices."""
from pathlib import Path
import json
import argparse
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from agentic.execution.acb.context import shared_messages, remember_operation
from agentic.execution.acb.store import ControlStore


def audit(path):
    trace = json.loads(path.read_bytes())
    acb = trace['acb']
    key = acb['acb_id']
    # Reconstruct a read-only timeline from finished operations and model admission events.
    # The temporary store has its own lease. No later replies or progress enter earlier calls.
    events = trace['events']
    prompts = {e['payload']['reservation']:e['payload']['messages']
               for e in events if e['event']=='model.input'}
    inputs = {e['payload']['operation_id']:prompts[e['payload']['reservation']]
              for e in events if e['event']=='model.output'}
    timeline = [(o['finished_at'],'op',o) for o in trace['operations'] if o.get('finished_at')]
    timeline.extend((e['time'],e['event'],e['payload']) for e in events
                    if e['event'] in ('model.input','model.output','goal.observed','goal.recheck'))
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        store = ControlStore(tmp)
        row = {k:acb[k] for k in ('acb_id','conversation_id','current_goal','budget','goal_constraints',
                                  'attempt_id','agent_epoch','deadline')}
        row.update(graph_revision=0,lease_until=acb['deadline'],desired='RUNNING',verified_progress={},
                   model_reservations={},spent={'tokens':0})
        with store.transaction() as db:
            db.execute('INSERT INTO parents VALUES(?,?,?,?,?,?)',
                       (key,row['conversation_id'],'audit','audit',1,json.dumps(row)))
            for stamp,kind,p in sorted(timeline,key=lambda x:x[0]):
                if kind=='op':
                    if p['owner'].get('acb_id')!=key:
                        continue
                    op = SimpleNamespace(**p)
                    db.execute('INSERT INTO native_operations VALUES(?,?,?)',(op.id,key,json.dumps(p)))
                    if op.id in inputs:
                        db.execute('INSERT INTO native_inputs VALUES(?,?)',
                                   (op.id,json.dumps(dict(messages=inputs[op.id]))))
                    with patch('time.time',return_value=stamp):
                        remember_operation(db,store,op,None)
                elif kind=='goal.observed':
                    row['verified_progress'][p['predicate']]=p
                elif kind=='goal.recheck':
                    for v in row['verified_progress'].values():
                        v['status']='NEEDS_RECHECK'
                elif kind=='model.output':
                    res=acb['model_reservations'][p['reservation']]
                    row['model_reservations'][p['reservation']]=res
                    row['spent']['tokens']+=res.get('tokens',0)-res['prompt_bound']-res['output_limit']
                elif kind=='model.input':
                    owner=p['owner']
                    row['graph_revision']=owner.get('graph_revision') or 0
                    original=p['messages']
                    planner=owner['call_id']=='turn-'+str(owner['agent_turn_id'])
                    res=acb['model_reservations'][p['reservation']]
                    # Counterfactual inputs only. Each call retains its archived budget.
                    new=shared_messages(db,row,original,None,{},res['output_limit'],owner=owner)
                    if new is original:
                        view=None
                    else:
                        added=next(m for m in new if m not in original)
                        view=json.loads(added['content'])['acb_context']
                        assert all(item['at']<=stamp+.001 for item in view['history'])
                    results.append(dict(timestamp=stamp,role='planner' if planner else 'auxiliary',
                                        call_id=owner['call_id'],projected=view))
                    row['spent']['tokens']+=res['prompt_bound']+res['output_limit']
    return results


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path,help='Mini-Benchmark results directory')
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    for label in ('B02','B04'):
        trace,=(args.archive/label/'runs/evaluations').glob('*/trace.json')
        results=audit(trace)
        (args.out/(label+'.json')).write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
        active=[i for i in results if i['projected']]
        print(label,'projected',len(active),'of',len(results),'auxiliary',
              sum(i['role']=='auxiliary' for i in active),'omitted',[i['call_id'] for i in results if not i['projected']])
        for item in active[-1]['projected']['history']:
            print(item['role'],item.get('capability',''),item.get('effect',''),item.get('status',''),
                  item.get('error',''),str(item.get('reason',''))[:65])
