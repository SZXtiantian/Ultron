import asyncio
import time
from agentic.sdk.errors import AgenticError
from .planning import PlanningAgent
from .lease import require
from .contracts import arguments, DORMANT, TERMINAL
from .ledger import charge
from .lease import heartbeat
from .memory import AgentMemory
from .store import ControlStore, uid


class ACBManager:
    def __init__(self,kernel):
        self.kernel=kernel
        self.store=ControlStore(kernel.config.root/'var/data/acb')
        self.agent=PlanningAgent(self)
        self.memory=AgentMemory(self.store)
        self.owner=uid()
        self.jobs={}
        self.signals={}
        self.verifiers={}
        self.runner=None
        self.ttl=10

    async def dispatch(self,method,payload):
        p=arguments(method,payload)
        conversation=p.get('conversation_id')
        if method=='acb_route':
            return await self.route(p)
        if method=='acb_create':
            conversation=conversation or 'cli'
            if 'conversation_epoch' in p and self.kernel.tasks.epoch_for(conversation)!=p['conversation_epoch']:
                raise AgenticError('cancelled','Superseded conversation')
            # A deployment may cap a replay below the current parent default, never raise it.
            cap=getattr(self.kernel.config,'kernel',{}).get('episode_token_cap')
            if cap:
                from .contracts import LIMITS
                budget=p.setdefault('budget',{})
                budget['tokens']=min(cap,budget.get('tokens',LIMITS['tokens']),LIMITS['tokens'])
            row=self.store.create(conversation,p.get('request_id') or uid(),p['goal'],p.get('acceptance_criteria',[]),p.get('budget',{}),p.get('replace'),p.get('sdk_checks'))
            if getattr(self,'harness_defaults',None) and row['agent_epoch']==0:
                with self.store.edit(row['acb_id']) as (_,parent):
                    parent.update(runtime_kind='harness',**self.harness_defaults)
                row=self.store.read(row['acb_id'])
            self.wake(row)
            return row
        if method=='acb_list':
            return self.store.list(conversation)
        child=self.store.child(p['sub_acb_id']) if method=='sub_acb_read' else None
        key=child['parent_acb_id'] if child else p.get('acb_id',p.get('parent_acb_id'))
        row=self.store.read(key)
        if conversation and conversation!=row['conversation_id']:
            raise AgenticError('unauthorized','ACB belongs to a different conversation')
        if method=='sub_acb_read':
            if p.get('summary'):
                return {k:v for k,v in child.items() if k not in ('artifact','source','report','source_trace','reconciliation','observation_source')}
            return child
        if method=='sub_acb_list':
            return self.store.children(key)
        if method=='acb_experience_search':
            return await self.memory.retrieve_experience(p['query'],'TASK',acb_id=key)
        if method=='acb_snapshot':
            return self.kernel.get_execution_snapshot(key)
        if method=='acb_operations':
            return [{k:v for k,v in op.items() if k!='result'} for op in self.agent.history(key)]
        if method=='acb_approve':
            self.kernel.scheduler.approve(key,p['operation_id'],p['allow'])
            return {'recorded':True}
        if method=='acb_read':
            if p.get('summary'):
                fields=('acb_id','runtime_version','current_execution_id','status','answer','evidence_refs',
                        'verified_progress','error','policy_revision','current_policy_revision','acceptance_criteria')
                return {**{k:row.get(k) for k in fields},'execution_state':bool(row.get('execution_state'))}
            return row
        if method=='acb_events':
            return self.store.events(key,p.get('cursor',0),p.get('limit',100))
        if method=='acb_export':
            bundle=self.memory.export_experience_bundle(key)
            from agentic.protocol.codec import encode, MAX_MESSAGE
            data=encode(bundle)
            if len(data)>MAX_MESSAGE-1024:
                from agentic.config import private_write
                path=self.store.path.parent/'exports'/f"{key}-{bundle['parent']['revision']}.json"
                private_write(path,data.decode())
                return {'schema_version':1,'artifact_path':str(path),'bytes':len(data)}
            return bundle
        if method=='acb_candidate':
            return self.memory.propose_skill_candidate(key,self.kernel.config.robot.get('backend','mock'))
        with self.store.edit(key,revision=p.get('revision')) as (db,row):
            if row['desired']=='CANCELLED' and method!='acb_cancel':
                raise AgenticError('acb_state','Cancellation already requested')
            if row['status'] in TERMINAL:
                if method=='acb_cancel':
                    return row
                raise AgenticError('acb_state','Parent ACB is terminal')
            if method=='acb_update':
                if not p['patch']:
                    raise AgenticError('arguments','Empty goal update')
                row.update(p['patch'])
                row['goal_generation']=row.get('goal_generation',0)+1
                row.update(status='QUEUED',desired='RUNNING')
            elif method=='acb_resume':
                if row['status'] not in ('WAITING_HUMAN','WAITING_EVENT','PAUSED'):
                    raise AgenticError('acb_state','Task is not paused')
                row.update(desired='RUNNING',status='QUEUED')
            elif method=='acb_cancel':
                row.update(desired='CANCELLED',status='CANCEL_REQUESTED')
            elif method=='acb_pause':
                if row['status']=='WAITING_HUMAN':
                    raise AgenticError('acb_state','Pending physical uncertainty requires reconciliation')
                row.update(desired='PAUSED',status='PAUSE_REQUESTED')
            self.store.event(db,key,method.replace('_','.',1),dict(desired=row['desired']))
        if method in ('acb_update','acb_cancel','acb_pause'):
            job=self.jobs.get(key)
            if job and not job.done():
                job.cancel()
                await asyncio.gather(job,return_exceptions=True)
            await self.kernel.scheduler.close_task(key)
            with self.store.edit(key) as (_,current):
                if current['desired']=='RUNNING':
                    current.update(status='QUEUED',lease_until=0,owner=None)
                else:
                    current.update(status=current['desired'],lease_until=0,owner=None)
            row=self.store.read(key)
        self.wake(row)
        return self.store.read(key)

    async def route(self,p):
        import json
        conversation=p.get('conversation_id','cli')
        rows=self.store.list(conversation)
        existing=next((r for r in rows if r['request_id']==p.get('request_id')),None)
        if p.get('replace') and any(r['acb_id']==p['replace'] for r in rows):
            old=next(r for r in rows if r['acb_id']==p['replace'])
            updated=await self.dispatch('acb_update',dict(acb_id=old['acb_id'],conversation_id=conversation,
                                        patch={'current_goal':p['goal']}))
            return {'intent':'UPDATE','acb':updated}
        if not rows or existing or p.get('replace'):
            return {'intent':'CREATE','acb':await self.dispatch('acb_create',p)}
        candidates={r['acb_id']:r for r in rows[-16:]}
        prompt=[{'role':'system','content':'Route this utterance within one conversation. Return JSON {intent, id, goal}. CREATE an independent task by default. READ, UPDATE, PAUSE, RESUME or CANCEL only when the user refers to an identifiable existing task. UPDATE goal must preserve all still applicable constraints. Never infer cross-task merging.'},
                {'role':'user','content':json.dumps(dict(request=p['goal'],tasks=[
                    dict(id=k,goal=r.get('current_goal',r['original_goal']),status=r['status']) for k,r in candidates.items()]),ensure_ascii=False)}]
        ident=self.kernel.models.start(prompt,conversation,False,True,'planning',
                     owner={'session_id':conversation,'acb_id':None,'source':'daemon'})['id']
        op=self.kernel.scheduler.operations[ident]
        await self.kernel.scheduler.events[ident].wait()
        if op.state!='succeeded':raise AgenticError(**op.error)
        try:
            decision=json.loads(op.result['content'])
            intent=decision['intent'].upper()
        except (ValueError,KeyError,AttributeError):
            raise AgenticError('intent','Daemon returned an invalid routing decision') from None
        if intent=='CREATE':
            return {'intent':intent,'acb':await self.dispatch('acb_create',p)}
        if intent not in ('READ','UPDATE','PAUSE','RESUME','CANCEL') or decision.get('id') not in candidates:
            raise AgenticError('intent','Task reference is ambiguous')
        key=decision['id']
        if 'conversation_epoch' in p and p['conversation_epoch']!=self.kernel.tasks.epoch_for(conversation):
            raise AgenticError('cancelled','Conversation changed during intent routing')
        args={'acb_id':key,'conversation_id':conversation}
        if intent=='UPDATE':args.update(revision=candidates[key]['revision'],patch={'current_goal':decision.get('goal')})
        row=await self.dispatch('acb_'+intent.lower(),args)
        return {'intent':intent,'acb':row}

    def wake(self,row):
        key=row['acb_id']
        if key in self.signals:
            self.signals[key].set()
        if row['status'] not in DORMANT and (key not in self.jobs or self.jobs[key].done()):
            self.jobs[key]=asyncio.create_task(self.run(key))

    def check_owner(self,owner):
        if not owner.get('agent_epoch'):
            return
        row=self.store.read(owner['acb_id'])
        require(row,(owner['attempt_id'],owner['agent_epoch']))
        if row['desired']!='RUNNING' or row['status'] in DORMANT or row.get('goal_generation',0)!=owner.get('goal_generation',0):
            raise AgenticError('stale_attempt','ACB no longer accepts this operation')
        if owner.get('graph_revision') and owner['graph_revision']!=row['graph_revision'] and self.kernel.retained_operations.get(owner.get('dispatch_id'))!=row['graph_revision']:
            raise AgenticError('stale_attempt','Graph revision superseded')

    async def run(self,key):
        try:
            lease=self.store.acquire(key,self.owner,self.ttl)
        except AgenticError as e:
            if e.code=='busy':return
            raise
        task=daemon=None
        try:
            row=self.store.read(key)
            if row.get('runtime_version')!=2:
                with self.store.edit(key,lease=lease) as (_,current):
                    current.update(status='WAITING_HUMAN',error={'code':'legacy_checkpoint',
                                   'message':'Historical worker checkpoint requires reconciliation'})
                return
            if row['execution_state'] and key not in self.kernel.graphs:
                from agentic.kernel.taskgraph import TaskGraph
                from agentic.execution.native_ir import compile_graph
                graph=TaskGraph(compile_graph(row['policy'],self.kernel.catalog.describe(),self.kernel.discovery.refresh()),row['graph_revision'])
                graph.restore(row['execution_state'],self.agent.history(key))
                self.kernel.graphs[key]=graph
                self.agent.checkpoint(key,lease,graph)
            history=self.agent.history(key)
            if row['agent_epoch']>1 and history:
                unresolved=[o for o in history if o['kind']=='command' and o['started_at']
                            and (o['state']!='succeeded' and (o.get('error') or {}).get('details',{}).get('command_may_have_been_sent',True))]
                for op in unresolved:
                    self.kernel.scheduler.resources.quarantine([r['name'] for r in op['resource_claims']],
                                                              'Unconfirmed operation '+op['id'])
                with self.store.edit(key,lease=lease) as (_,current):
                    from .planning import message
                    current['agent_context'].append(message({'reconciled_operations':[
                        {k:o[k] for k in ('id','capability','state','result','error')} for o in history if o['kind']!='model'],
                        'execution_state':current['execution_state'],'uncertain':[o['id'] for o in unresolved]}))
            if row.get('runtime_kind', 'native') in ('offline', 'offline-team'):
                from ..harness.runtime import offline_turn
                task = asyncio.create_task(offline_turn(self, key, lease))
                while not task.done():
                    await asyncio.wait([task], timeout=min(1, self.ttl / 4))
                    with self.store.edit(key, lease=lease) as (_, current):
                        heartbeat(current, self.ttl)
                        if current['desired'] != 'RUNNING':
                            current['status'] = current['desired']
                            return
                        if time.time() >= current['deadline']:
                            raise AgenticError('budget', 'Task deadline reached')
                task.result()
                return
            if self.kernel.world:
                from .verification import VerificationDaemon
                daemon=VerificationDaemon(self.kernel,row,lease)
                if daemon.config.enabled:
                    self.verifiers[key]=daemon
                    await daemon.start()
            recovery=row.get('grasp_recovery',{}).get('active')
            if (row.get('agent_phase')=='EXECUTING' and row['desired']=='RUNNING' and key in self.kernel.graphs
                    and (not recovery or recovery['stage']=='retry')):
                task=asyncio.create_task(self.agent.drive(key,lease,self.kernel.graphs[key]))
                while not task.done():
                    await asyncio.wait([task],timeout=self.ttl/4)
                    with self.store.edit(key,lease=lease) as (_,current):
                        heartbeat(current,self.ttl)
                feedback=task.result()
                task=None
                with self.store.edit(key,lease=lease) as (_,current):
                    current['agent_context'].append(feedback)
                    if current['status']!='WAITING_EVENT':
                        current['agent_phase']='PLANNING'
            while True:
                row=self.store.read(key)
                if row['desired']!='RUNNING':
                    with self.store.edit(key,lease=lease) as (_,current):
                        current['status']=current['desired']
                    return
                if row['status'] in DORMANT:return
                if time.time()>=row['deadline']:raise AgenticError('budget','Task deadline reached')
                if task is None:
                    if row.get('runtime_kind')=='harness':
                        from ..harness.autonomous import Supervisor
                        task=asyncio.create_task(Supervisor(self,key,lease).run())
                    else:
                        task=asyncio.create_task(self.agent.turn(key,lease))
                await asyncio.wait([task],timeout=min(1,self.ttl/4))
                with self.store.edit(key,lease=lease) as (_,current):
                    heartbeat(current,self.ttl)
                if task.done():
                    task.result()
                    task=None
        except Exception as exc:
            error=exc.to_dict() if isinstance(exc,AgenticError) else {'code':'agent_error','message':str(exc)}
            if error['code']=='stale_attempt':return
            with self.store.edit(key,lease=lease) as (db,row):
                row['error']=error
                row['status']=row['desired'] if row['desired']!='RUNNING' else (
                    'FAILED' if error['code']=='budget' or row.get('grasp_recovery',{}).get('failures') else 'WAITING_HUMAN')
                self.store.event(db,key,'agent.stopped',error)
        finally:
            if daemon:
                if self.verifiers.get(key) is daemon:self.verifiers.pop(key,None)
                try:await daemon.stop()
                except Exception as exc:
                    with self.store.transaction() as db:
                        self.store.event(db,key,'verification.cleanup_error',dict(reason=str(exc)))
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
            await self.kernel.scheduler.close_task(key)
            for scope,entry in list(self.kernel.tasks.scopes.items()):
                if entry['task_id']==key:await self.kernel.tasks.release_scope(scope)
            try:
                with self.store.edit(key,lease=lease) as (_,row):
                    row.update(owner=None,lease_until=0)
                    if row['status'] in TERMINAL and not row['memory_refs']:
                        record=dict(goal=row['current_goal'],status=row['status'],graph_revision=row['graph_revision'],
                                    evidence=row['evidence_refs'],error=row.get('error'),spent=row['spent'],
                                    elapsed_s=time.time()-row['created_at'])
                        row['memory_refs']=[self.memory.append(_,key,'experience',record)]
            except AgenticError as exc:
                if exc.code!='stale_attempt':raise

    async def scan(self):
        while True:
            for row in self.store.list():
                if row['lease_until']<=time.time():
                    self.wake(row)
            self.jobs={k:t for k,t in self.jobs.items() if not t.done()}
            await asyncio.sleep(1)

    def start(self):
        self.runner=asyncio.create_task(self.scan())

    async def stop(self):
        jobs=[t for t in [self.runner,*self.jobs.values()] if t is not None]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs,return_exceptions=True)
