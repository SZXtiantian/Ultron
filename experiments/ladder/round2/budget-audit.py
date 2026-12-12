import sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from agentic.execution.acb.context import prepare,facts
from agentic.execution.acb.planning import message
from agentic.execution.acb.ledger import remaining
t=json.loads(next(Path(sys.argv[2]).glob('runs/evaluations/*/trace.json')).read_bytes())
a=t['acb']; ctx=a['agent_context']; state=dict(original_goal=a['original_goal'],goal=a['current_goal'],constraints=a['goal_constraints'],criteria=a['acceptance_criteria'],remaining={k:remaining(a,k) for k in a['budget']},graph_revision=a['graph_revision'])
left=state['remaining']['model_calls']
if left is not None:state['model_allowance']={'remaining_total':left,'planning_before_last_call':max(0,left-1),'last_call_uses':['verification','recovery','policy submission']}
msg,meta=prepare(ctx,state,a,t['operations'],{})
used=[(o['result']['usage']) for o in t['operations'] if o['capability']=='llm.chat' and (o.get('result') or {}).get('usage')]
x=json.loads(msg[-1]['content'])['execution']; g=a['execution_state']
assert x['goal']==a['current_goal'] and x['verified_progress']==a['verified_progress'] and sum(map(len,x['nodes'].values()))==len(g['states'])
out=dict(remaining=state['remaining']['tokens'],used=a['spent']['tokens'],provider={k:sum(v.get(k,0) for v in used) for k in ('prompt_tokens','completion_tokens','total_tokens')},provider_receipts=len(used),old_prompt_bound=len(json.dumps([*ctx,message(state)],ensure_ascii=False).encode())+1024,compaction=meta,objects=x['objects'],nodes=x['nodes'],goal=x['goal'],evidence=x['effects'])
Path(sys.argv[3]).write_text(json.dumps(out,indent=2));print(out['old_prompt_bound'],out['remaining'],meta['after'],len(x['objects']),len(g['states']))
