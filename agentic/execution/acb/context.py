"""Model-facing projections of the owned ACB journal. Graph inputs remain in the graph."""
import json
import math
from agentic.sdk.contracts import CONTRACTS


def measure(messages, reservations=()):
    raw=len(json.dumps(messages,ensure_ascii=False,separators=(',',':')).encode())
    images=sum(1 for m in messages if isinstance(m['content'],list) for p in m['content'] if isinstance(p,dict) and p.get('type')=='image_artifact')
    ratios=[r['prompt_tokens']/r['input_bytes'] for r in reservations if r.get('prompt_tokens') and r.get('input_bytes')]
    density=max([.4,*ratios[-8:]])
    estimate=math.ceil(raw*density)+images*1024+16*len(messages)
    bound=raw+1024+images*4096
    return dict(input_bytes=raw,images=images,message_count=len(messages),estimated_input=estimate,reservation_input=bound)


def project(value):
    if isinstance(value,list):
        return [project(v) for v in value]
    if not isinstance(value,dict):return value
    if isinstance(value.get('operation_plan'),dict) and isinstance(value.get('candidates'),list) and 'candidate_index' in value['operation_plan']:
        plan=value['operation_plan']
        return {**{k:value[k] for k in ('status','reason','instance_id','object_id','observation_id','step_budget','recovery_operation') if k in value},
                'operation_plan':{k:v for k,v in plan.items() if k in ('approach','contact','inspection','clearance','transit','release','retreat','estimated_steps','trajectory_check','effect_requirements')},
                'selected_index':plan.get('candidate_index'),
                'candidate_count':len(value.get('candidates',[])),
                'alternatives':[{k:p.get(k) for k in ('candidate_index','candidate_id','estimated_steps')} for p in value.get('alternatives',[])]}
    if isinstance(value.get('candidates'),list) and value['candidates'] and isinstance(value['candidates'][0],dict) and 'position_m' in value['candidates'][0]:
        return {**{k:value[k] for k in ('status','reason','method','instance_id','object_id','observation_id') if k in value},
                'candidate_count':len(value['candidates']),'candidate_fields':list(value['candidates'][0])}
    return {k:project(v) for k,v in value.items()}


def facts(row,ops):
    graph=row.get('execution_state') or {}
    identities={};effects={};plans={};failures=[];latest={};last_motion=0
    for op in ops:
        name=op['capability'];v=op.get('result') or {}
        if not isinstance(v,dict):continue
        if op.get('kind')=='command':last_motion=max(last_motion,op.get('finished_at') or op.get('started_at') or 0)
        keys=('status','reason','object_id','instance_id','observation_id','artifact_id','name','effect','target',
              'position_m','angles_rad','orientation_xyzw','center_m','extent_m','acquired_at','step_budget','opening','target_opening','target_reached','command_completed','remaining_steps','step')
        rec={'operation':op['id'],**{k:v[k] for k in keys if k in v}}
        if name=='perception.locate' and v.get('status')=='PASS' and v.get('object_id'):identities[v['object_id']]=rec
        if name=='grasp.plan' and v.get('status')=='PASS' and v.get('operation_plan'):
            plan=v['operation_plan']
            plans[v.get('object_id',op['id'])]=dict(operation=op['id'],object_id=v.get('object_id'),
                    observation_id=v.get('observation_id'),destination_id=plan.get('destination_id'),
                    steps=plan.get('estimated_steps'),selected=plan.get('candidate_id'),
                    stages=[k for k in ('approach','contact','inspection','clearance','transit','release','retreat') if k in plan],
                    result_reference='operation.read')
        if name=='evidence.verify':
            scope=v.get('effect') or v.get('goal')
            effects[(scope,json.dumps(v.get('target'),sort_keys=True),v.get('destination_id'))]={
                **rec,'verified_goal_or_predicate':v.get('goal')}
        if name=='evidence.terminal_frame' and op.get('state')=='succeeded' and v.get('image_available'):
            latest['terminal_'+v.get('view','final')]={**rec,'source_operation_id':v.get('source_operation_id')}
        if v.get('status') in ('FAIL','UNKNOWN') or op.get('state') in ('failed','unknown'):
            failures.append({'operation':op['id'],'capability':name,'error':op.get('error'),'status':v.get('status'),'reason':v.get('reason')})
        if op.get('state')=='succeeded' and name in ('robot.status','robot.snapshot','robot.arm_pose','robot.move_tip','robot.set_gripper','robot.gripper_state'):
            latest[name]=rec
            if name=='robot.snapshot':latest['frame_acquired']=v.get('acquired_at',op['started_at'])
    latest['frame_current']=latest.get('frame_acquired',0)>=last_motion and bool(latest.get('robot.snapshot'))
    # Keep exact links to every repeated failure, once per distinct cause.
    groups={}
    for entry in failures:
        key=(entry['capability'],entry['status'],entry['reason'],json.dumps(entry['error'],sort_keys=True))
        if key not in groups:
            groups[key]={**entry,'operations':[]}
        groups[key]['operations'].append(entry['operation'])
    failures=[{k:v for k,v in g.items() if k!='operation'} for g in groups.values()]
    states=graph.get('states',{})
    return dict(goal=row['current_goal'],original_goal=row['original_goal'],constraints=row['goal_constraints'],criteria=row['acceptance_criteria'],
                verified_progress=row.get('verified_progress',{}),policy_revision=row.get('policy_revision'),graph_revision=row['graph_revision'],
                state_revision=graph.get('state_revision'),nodes={s:[n for n,value in states.items() if value==s] for s in sorted(set(states.values()))},
                ready_dependencies={n:{'cached_input':True,'graph_revision':row['graph_revision'],'node':n}
                                    for n in graph.get('ready_inputs',{})},
                evidence_refs=row.get('evidence_refs',[]),errors=graph.get('errors',{}),
                device=latest,objects=list(identities.values()),effects=list(effects.values()),failures=failures,
                current_barriers=graph.get('effect_barriers',{}),plans=list(plans.values()),
                policy_ref={'revision':row.get('policy_revision'),'graph':row['graph_revision']})


def prepare(context,state,row,ops,client,force=False):
    history=row.get('model_reservations',{}).values()
    remaining=row['budget']['tokens']-row['spent']['tokens']
    window=client.get('context_tokens',64000);output=client.get('output_tokens',8192)
    def msg(v):return {'role':'user','content':json.dumps(v,ensure_ascii=False,separators=(',',':'))}
    before=measure([*context,msg(state)],history)
    future=min(output*2,max(0,remaining//8))
    message_limit=CONTRACTS['llm.chat'].input_schema['properties']['messages']['maxItems']
    def fits(m):
        return (m['message_count']<=message_limit and m['estimated_input']<=.78*(window-output)
                and m['reservation_input']+output<=remaining-future)
    if not force and fits(before):return [*context,msg(state)],None
    state={**state,'execution':facts(row,ops),'history_access':'Use operation.read(id=...) inside a Policy to bind full result data. Facts and failures are timestamped receipts; check frame_current before planning.'}
    if any(key.startswith('terminal_') for key in state['execution']['device']):
        state['terminal_evidence_contract']=(
            'A terminal image has already been acquired. For an independent check of the entire current goal, '
            'evidence.verify accepts its artifact_id alone as a direct SYSTEM_CALL. A custom predicate checks '
            'only that predicate. Verification can report PASS, FAIL or UNKNOWN.')
    state.pop('registered_sdk',None)
    # Restore the bootstrap, one recent decision and its feedback, plus authoritative state.
    tail=context[-2:] if len(context)>2 else context[1:]
    tail=[m for m in tail if len(json.dumps(m))<20000]
    messages=[context[0],*tail,msg(state)]
    after=measure(messages,history)
    if not fits(after) and tail:
        messages=[context[0],msg(state)]
        after=measure(messages,history)
    if after['reservation_input']+output>remaining-future:
        # The durable ledger and graph retain full receipts. Keep all IDs while sharing repeated field labels.
        exact=state['execution']
        for name in ('failures','objects','effects','plans'):
            records=exact[name]
            fields=sorted({k for r in records for k in r})
            exact[name]={'fields':fields,'rows':[[r.get(k) for k in fields] for r in records]}
        messages=[context[0],msg(state)]
        after=measure(messages,history)
    available=remaining-after['reservation_input']
    output_limit=max(1,min(output,available-future if available-future>=1024 else available))
    return messages,dict(before=before,after=after,remaining=remaining,window=window,
                         reserved_output=output_limit,future_work=future)
