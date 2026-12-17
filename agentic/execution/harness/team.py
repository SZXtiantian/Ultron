"""Parent-owned offline delegations. No changes to execution children."""
from uuid import uuid4
import json
import time

SCOPES = {'planner':{'scene','task'},'verification':{'evidence'},'recovery':{'task','evidence'}}


def reserve(runtime, requests):
    if len(requests)>2 or len({role for role,_,_ in requests}) != len(requests):
        raise ValueError('capacity')
    jobs = []
    runtime.row()
    with runtime.store.edit(runtime.key,lease=runtime.lease) as (_,r):
        agents = r.setdefault('team',{})
        if any(a['state']=='busy' for a in agents.values()):
            raise RuntimeError('unresolved activation')
        if r['desired']!='RUNNING':
            raise RuntimeError('inactive parent')
        if r.get('test_calls',0)+len(requests)+1 > r['test_limit']:
            raise RuntimeError('quota')
        for role,scope,task in requests:
            if scope not in SCOPES.get(role,set()) or not isinstance(task,str):
                raise PermissionError(role)
            agent = agents.setdefault(role,dict(parent_acb_id=runtime.key,
                parent_agent_id=r['agent_id'],agent_id='a'+uuid4().hex[:24],
                role=role,session_id=str(uuid4())))
            agent['resume'] = 'advice' in agent
            agent.update(state='busy',scope=scope,task=task,activation_id=uuid4().hex,
                         request_id=uuid4().hex,epoch=r['agent_epoch'],
                         deadline=min(time.time()+10,r['deadline']))
            jobs.append(dict(agent))
        r['test_calls']=r.get('test_calls',0)+len(jobs)
    return jobs


def accept(runtime, results):
    runtime.row()
    with runtime.store.edit(runtime.key,lease=runtime.lease) as (db,r):
        if r['desired']!='RUNNING':
            raise RuntimeError('inactive parent')
        pending = {a['request_id']:a for a in r['team'].values() if a['state']=='busy'}
        if len(results)!=len(pending):
            raise ValueError('incomplete result')
        for item in results:
            agent = pending.pop(item['request_id'],None)
            if not agent or agent['deadline']<=time.time() or agent['epoch']!=r['agent_epoch'] or any(
                    item[k]!=agent[k] for k in ('session_id','activation_id','role','agent_id')):
                raise ValueError('stale result')
            agent.update(state='idle',advice=item['result'])
            runtime.store.event(db,runtime.key,'harness.advice',agent)


async def delegate(runtime, requests):
    jobs = reserve(runtime,requests)
    request = dict(id=uuid4().hex,jobs=jobs)
    response = (await runtime.run(json.dumps(request)))['reply']
    if response['id']!=request['id']:
        raise ValueError('wrong envelope')
    accept(runtime,response['results'])
    return response['results']
