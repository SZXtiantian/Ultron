"""ACB registry, Kernel-owned workers, bounded admission and durable lifecycle."""
from agentic.kernel.deadlines import bounded
import asyncio,hashlib,json,re,time,uuid
from collections import deque
from agentic.config import new_token,private_write
from agentic.sdk.errors import AgenticError
from agentic.execution.compiler import compile_policy
from agentic.kernel.resources import Resources
from agentic.kernel.requests import ResourceClaim
from agentic.kernel import processes

TERMINAL={'succeeded','failed','cancelled','cleanup_failed','interrupted'}
ID=re.compile(r'[A-Za-z0-9_-]{1,64}\Z')

class Tasks:
    def __init__(self,config,scheduler):
        self.config=config;self.scheduler=scheduler;self.records={};self.jobs={};self.endpoint=None;self.maintenance=None;self.scopes={};self.epoch_path=config.root/'var/data/conversation_epochs.json'
        self.epochs=json.loads(self.epoch_path.read_text()) if self.epoch_path.exists() else {};self.boot_id=uuid.uuid4().hex
        self.events=deque(maxlen=2000);self.sequence=0;self.event_path=config.root/'var/log/tasks.jsonl'
        if self.event_path.exists():
            with self.event_path.open(encoding='utf-8') as stream:
                for line in stream:
                    try:
                        event=json.loads(line);self.sequence=max(self.sequence,event['seq']);self.events.append(event)
                    except (ValueError,KeyError):continue
        self.workers=Resources(policy=config.kernel.get('scheduling','fifo'),capacities={'runtime.worker':config.kernel.get('max_workers',4)})
        self.scheduler.group_for=lambda key:self.records[key]['conversation_id'] if key in self.records else key
        self.scheduler.on_event=self.operation_event
        # Recover facts, never resume scripts after a Kernel restart.
        for path in (config.root/'var/tasks').glob('*/acb.json'):
            try:
                row=json.loads(path.read_text())
                if row['state'] not in TERMINAL:
                    row.update(state='interrupted',finished_at=time.time(),error={'code':'kernel_restarted','message':'Task interrupted; not resumed'})
                    private_write(path,json.dumps(row))
                    for name in row.get('last_motion_resources',[]):self.scheduler.resources.quarantine([name],'Kernel restarted during physical execution')
            except (ValueError,KeyError,OSError):continue
    def publish(self,kind,task_id,**data):
        self.sequence+=1
        row=self.records.get(task_id,{})
        event={'seq':self.sequence,'time':time.time(),'kind':kind,'acb_id':task_id,'conversation_id':row.get('conversation_id'),'request_id':row.get('request_id'),**data}
        self.events.append(event)
        with self.event_path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(event,ensure_ascii=False)+'\n')
    def operation_event(self,op):
        row=self.records.get(op.task_id)
        if row:
            graph=row.setdefault('operation_graph',{})
            graph[op.id]={'id':op.id,'capability':op.capability,'dependencies':op.dependencies,'source_node':op.source_node,'app_call':op.app_call,'state':op.state,'queue':op.queue,'kind':op.kind,'owner':op.owner,'resource_claims':op.resource_claims,'uncertain_resources':op.uncertain_resources,'ready_at':op.ready_at,'queue_wait_s':op.queue_wait_s}
            if op.state=='running' and self.scheduler.catalog.get(op.capability).motion:
                row['last_motion_resources']=sorted(set(row.get('last_motion_resources',[]))|set(op.uncertain_resources))
            # Keep the last physical uncertainty until finalization confirms all operations.
            current=[entry for entry in self.scheduler.operations.values() if entry.task_id==op.task_id and entry.state not in {'succeeded','failed','timed_out','cancelled','blocked'}]
            row['waiting_reason']=None if any(entry.state=='running' for entry in current) else next((entry.waiting_reason for entry in current if entry.waiting_reason),None)
            self.save(row)
        self.publish('operation',op.task_id,operation={k:v for k,v in op.to_dict().items() if k not in ('result',)})
    def save(self,row):
        private_write(self.config.root/'var/tasks'/row['id']/'acb.json',json.dumps(self.view(row),ensure_ascii=False))
    def view(self,row):return {k:v for k,v in row.items() if not k.startswith('_') and k!='secret'}
    def load(self,key):
        if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{32}',key):raise AgenticError('not_found','Invalid ACB ID')
        if key in self.records:return self.records[key]
        try:return json.loads((self.config.root/'var/tasks'/key/'acb.json').read_text())
        except (OSError,ValueError):raise AgenticError('not_found','ACB not found') from None
    def list(self,conversation_id=None,limit=100):
        rows={key:self.view(row) for key,row in self.records.items()}
        for path in (self.config.root/'var/tasks').glob('*/acb.json'):
            if path.parent.name in rows:continue
            try:
                row=json.loads(path.read_text())
                if row.get('id')==path.parent.name:rows[row['id']]=row
            except (OSError,ValueError,KeyError):continue
        selected=[r for r in rows.values() if conversation_id in (None,r.get('conversation_id'))]
        selected.sort(key=lambda r:(r.get('state') in TERMINAL,-r.get('created_at',0)))
        return [{k:v for k,v in row.items() if k not in ('graph','operation_graph')} for row in selected[:limit]]
    def active(self):return [r for r in self.records.values() if r['state'] not in TERMINAL]
    def epoch_for(self,conversation_id):return self.boot_id+':'+str(self.epochs.get(conversation_id,0))
    def submit(self,source,*,conversation_id='cli',request_id=None,request=None,plan_only=False,after=None,replace=None,conversation_epoch=None):
        if self.maintenance:raise AgenticError('busy','Kernel is reserved for maintenance')
        if not isinstance(conversation_id,str) or not ID.fullmatch(conversation_id):raise AgenticError('arguments','Invalid conversation ID')
        if conversation_epoch is not None and conversation_epoch!=self.epoch_for(conversation_id):raise AgenticError('cancelled','Conversation stopped after this draft was created')
        request_id=request_id or uuid.uuid4().hex
        if not isinstance(request_id,str) or not ID.fullmatch(request_id):raise AgenticError('arguments','Invalid request ID')
        ledger=self.config.root/'var/data/submissions'/conversation_id/(request_id+'.json')
        digest=hashlib.sha256(source.encode()).hexdigest() if isinstance(source,str) else ''
        if ledger.exists():
            old=json.loads(ledger.read_text())
            if old['sha256']!=digest:raise AgenticError('duplicate','Request already submitted with different source')
            return self.view(self.load(old['id']))
        if len(self.active())>=self.config.kernel.get('max_tasks',64):raise AgenticError('busy','Task admission limit reached')
        _,graph=compile_policy(source,self.scheduler.catalog.capabilities)
        if request is not None and (not isinstance(request,str) or len(request)>64000):raise AgenticError('arguments','Invalid request text')
        after=after or []
        if not isinstance(after,list) or len(after)>16:raise AgenticError('arguments','Invalid task dependencies')
        for key in after:self.load(key)
        from agentic.execution.apps import Apps
        apps=Apps(self.config.root,None)
        configurations={name:apps.configuration(name)['values'] for name in apps.entries}
        if replace:
            prior=self.load(replace)
            if prior['conversation_id']!=conversation_id or prior['state']!='queued':raise AgenticError('already_started','Only a queued task in this conversation can be replaced')
            self.cancel(replace,'replaced')
        key=uuid.uuid4().hex
        row={'id':key,'acb_id':key,'conversation_id':conversation_id,'request_id':request_id,'conversation_epoch':self.epoch_for(conversation_id),'state':'queued',
             'created_at':time.time(),'started_at':None,'finished_at':None,'source_sha256':digest,
             'policy':self.config.kernel.get('scheduling','fifo'),'after':after,'replaces':replace,'pid':None,
             'waiting_reason':'admission','plan_only':bool(plan_only),'cancel_reason':None,'graph':graph,
             'secret':new_token(),'_source':source,'_configurations':configurations}
        self.records[key]=row
        directory=self.config.root/'var/tasks'/key
        private_write(directory/'policy.py',source)
        if request is not None:private_write(directory/'request.txt',request)
        private_write(directory/'configurations.json',json.dumps(configurations))
        private_write(ledger,json.dumps({'id':key,'sha256':digest}))
        self.save(row);self.publish('task',key,state='queued')
        self.jobs[key]=asyncio.create_task(self.run(row))
        return self.view(row)
    def cancel(self,key,reason='operator'):
        row=self.load(key)
        if row['state'] in TERMINAL:return self.view(row)
        if row['state'] in ('cancelling','finalizing'):return self.view(row)
        row.update(state='cancelling',cancel_reason=str(reason)[:128],waiting_reason='cleanup')
        self.save(row);self.publish('task',key,state='cancelling')
        self.jobs[key].cancel()
        # A task cancelled before its first instruction still requires finalization.
        if not row.get('_entered'):self.jobs[key]=asyncio.create_task(self.finish(row,{'ok':False,'error':{'code':'cancelled','message':'Task cancelled before execution'}}))
        return self.view(row)
    def stop_conversation(self,conversation_id):
        if not isinstance(conversation_id,str) or not ID.fullmatch(conversation_id):raise AgenticError('arguments','Invalid conversation ID')
        self.epochs[conversation_id]=self.epochs.get(conversation_id,0)+1
        private_write(self.epoch_path,json.dumps(self.epochs))
        keys=[r['id'] for r in self.active() if r['conversation_id']==conversation_id]
        for key in keys:self.cancel(key,'conversation_stopped')
        return {'cancelling':keys}
    async def begin_scope(self,key,app_id,name,*,native=None):
        from agentic.execution.app_config import read_toml
        from agentic.execution.apps import Apps
        apps=Apps(self.config.root,None)
        if app_id not in apps.entries:raise AgenticError('unknown_app','App not found')
        manifest=read_toml(self.config.root/'apps'/app_id/'app.toml','app_manifest')
        names=manifest.get('resource_scopes',{}).get(name)
        if not names:raise AgenticError('arguments','Scope not declared in App manifest')
        if any(v['task_id']==key for v in self.scopes.values()):raise AgenticError('resources','Nested resource scopes are forbidden')
        row=self.load(key) if native is None else {'conversation_id':native['session_id'],'state':'running'}
        if self.config.robot.get('backend','mock')=='mock':names=[n.replace('robot.','mock.') for n in names]
        scope=uuid.uuid4().hex
        entry={'task_id':key,'manager':self.scheduler.resources.acquire([ResourceClaim(n) for n in names],owner=key+':scope',group=row['conversation_id'],acb_id=key,source='phase'),
               'names':names,'state':'waiting','acquired':False}
        self.scopes[scope]=entry;row['waiting_reason']='phase_resources'
        if native is None:self.save(row)
        async def acquire():
            try:
                await entry['manager'].__aenter__();entry['acquired']=True
                if native:self.scheduler.check_owner(native)
                if row['state']!='running':raise AgenticError('task_expired','Task stopped')
                self.scheduler.resources.scopes[scope]=frozenset(names);entry['state']='acquired';row['waiting_reason']=None
                self.publish('scope',key,scope_id=scope,resources=names,state='acquired')
            except AgenticError as error:entry.update(state='failed',error=error.to_dict())
        entry['job']=asyncio.create_task(acquire())
        return {'id':scope}
    def scope_status(self,key,scope):
        entry=self.scopes.get(scope)
        if not entry or entry['task_id']!=key:raise AgenticError('resources','Scope unavailable')
        if entry['state']=='failed':raise AgenticError(**entry['error'])
        return {'state':entry['state']}
    async def release_scope(self,scope):
        entry=self.scopes.pop(scope)
        if not entry['job'].done():entry['job'].cancel()
        await asyncio.gather(entry['job'],return_exceptions=True)
        self.scheduler.resources.scopes.pop(scope,None)
        if entry['acquired']:await entry['manager'].__aexit__(None,None,None)
    async def end_scope(self,key,scope):
        entry=self.scopes.get(scope)
        if not entry or entry['task_id']!=key:raise AgenticError('resources','Scope unavailable')
        if any(op.task_id==key and op.scope_id==scope and op.state not in {'succeeded','failed','timed_out','blocked','cancelled'} for op in self.scheduler.operations.values()):
            raise AgenticError('resources','Cannot release scope while operations are active')
        await self.release_scope(scope);self.publish('scope',key,scope_id=scope,state='released')

    def trace(self,key,node_id,state,value=None):
        row=self.load(key);graph=row['graph'];nodes={n['id']:n for n in graph['nodes']};node=nodes.get(node_id)
        if node is None or state not in ('running','succeeded','branch'):raise AgenticError('arguments','Invalid graph trace')
        if state=='branch':
            if node['kind']!='If' or node['state']!='running' or type(value)is not bool:raise AgenticError('graph_state','Invalid branch decision')
            node['selected']=value
            for child in graph['nodes']:
                if any(g['node']==node_id and g['value']!=value for g in child['guards']):child['state']='skipped'
        elif state=='running':
            if node['state']!='pending':raise AgenticError('graph_state','Source node cannot execute twice or after pruning')
            parents=[e['from'] for e in graph['edges'] if e['to']==node_id and e['kind']=='control']
            guard_parents={g['node'] for g in node['guards']}
            if any(nodes[p]['state'] not in ('succeeded','skipped') and p not in guard_parents for p in parents):
                raise AgenticError('graph_dependency','Source node is not ready')
            if any(nodes[g['node']].get('selected')!=g['value'] for g in node['guards']):raise AgenticError('graph_guard','Inactive branch')
            node['state']=state
        else:
            if node['state']!='running':raise AgenticError('graph_state','Only an active source node can complete')
            node['state']=state
        row['source_node']=node_id;self.publish('node',key,node_id=node_id,state=state)
    async def run_graph(self,row):
        from agentic.execution.native_ir import compile_graph
        from agentic.kernel.taskgraph import TaskGraph
        from agentic.execution.apps import Apps
        from agentic.execution.acb.reconciliation import READ_ONLY
        key=row['id']
        apps=self.refresh_extensions()
        graph=TaskGraph(compile_graph(row['_source'],self.scheduler.catalog.describe(),apps))
        marker=self.config.root/'var/data/acb/managed'/row['conversation_id']/row['request_id']
        mode=marker.read_text() if marker.is_file() else None
        async def dispatch(node,n,params):
            name=n['capability_id']
            if mode and (name=='llm.chat' or mode=='observe' and name not in READ_ONLY):
                raise AgenticError('acb_contract','Capability outside the archived execution contract')
            owner=dict(session_id=row['conversation_id'],acb_id=key,agent_epoch=None,
                       origin='dag_node',source='dag_node',graph_revision=1,policy_revision=1,
                       node_id=node,call_id=node,attempt_id=key,agent_turn_id=None,
                       causal_operation_ids=[graph.operations[d] for d in n['dependencies'] if d in graph.operations])
            op_id=self.scheduler.submit(key,name,params,owner=owner,source_node=node,timeout=graph.cache.get(n.get('timeout_binding')))
            graph.operations[node]=op_id
            await self.scheduler.events[op_id].wait()
            op=self.scheduler.get(key,op_id)
            if op['state']!='succeeded':raise AgenticError(**op['error'])
            return op['result']
        def checkpoint(g):
            row['execution_state']=g.snapshot()
            self.save(row)
        result=await graph.run(dispatch,checkpoint)
        for stmt in row['graph']['nodes']:
            states=[graph.states[k] for k,n in graph.nodes.items() if n['source_location'][0]==stmt['line']]
            stmt['state']='succeeded' if 'SUCCEEDED' in states else 'failed' if 'FAILED' in states else 'skipped'
        return dict(ok=not graph.errors,result=result,error=next(iter(graph.errors.values()),None),
                    receipts=row.get('_receipts',[]),execution_dag=graph.graph,dag_trace=graph.snapshot())

    async def run(self,row):
        row['_entered']=True
        report={'ok':False,'error':{'code':'task_process','message':'Task did not complete'}}
        try:
            manager=self.workers.acquire(['runtime.worker'],owner=row['id'],group=row['conversation_id'],acb_id=row['id'],source='worker')
            acquired=False
            async def admit():
                nonlocal acquired
                while row['after']:
                    parents=[self.load(key) for key in row['after']]
                    if any(p['state'] in TERMINAL and p['state']!='succeeded' for p in parents):raise AgenticError('dependency_failed','Preceding task did not succeed')
                    if all(p['state']=='succeeded' for p in parents):break
                    row['waiting_reason']='task_dependency';await asyncio.sleep(.05)
                row['waiting_reason']='worker_capacity'
                await manager.__aenter__();acquired=True
            try:
                await bounded(admit(),self.config.kernel.get('queue_timeout',300))
                row.update(state='running',started_at=time.time(),waiting_reason=None);self.save(row);self.publish('task',row['id'],state='running')
                if row['plan_only']:report={'ok':True,'script':row['_source'],'executed':False}
                else:
                    report=await bounded(self.run_graph(row),self.config.task_timeout)
            finally:
                if acquired:await manager.__aexit__(None,None,None)
        except asyncio.CancelledError:report={'ok':False,'error':{'code':'cancelled','message':'Task stopped; inspect operation records for physical state'}}
        except asyncio.TimeoutError:report={'ok':False,'error':{'code':'task_timeout','message':'Task admission or execution deadline exceeded'}}
        except AgenticError as error:report={'ok':False,'error':error.to_dict()}
        except Exception:report={'ok':False,'error':{'code':'task_process','message':'Task execution failed'}}
        finally:await self.finish(row,report)
    async def finish(self,row,report):
        if row.get('_finalizing'):return
        row['_finalizing']=True;row['state']='finalizing';self.save(row)
        await processes.terminate(row.get('_process'))
        clean=await self.scheduler.close_task(row['id'])
        for scope,entry in list(self.scopes.items()):
            if entry['task_id']==row['id']:
                await self.release_scope(scope)
        operations=[op.to_dict() for op in self.scheduler.operations.values() if op.task_id==row['id']]
        if report.get('ok') and any(op['state']!='succeeded' for op in operations):report={'ok':False,'error':{'code':'task_incomplete','message':'Task left failed or unfinished operations'}}
        cancelled=row['cancel_reason'] is not None or (report.get('error') or {}).get('code')=='cancelled'
        row.update(state=('cleanup_failed' if not clean else 'cancelled' if cancelled else 'succeeded' if report.get('ok') else 'failed'),
                   finished_at=time.time(),waiting_reason=None,error=report.get('error'))
        if clean and not any(op.get('error',{}).get('details',{}).get('command_may_have_been_sent') for op in operations if op.get('error')):row['last_motion_resources']=[]
        for node in row.get('graph',{}).get('nodes',[]):
            if node['state']=='pending':node['state']='skipped' if report.get('ok') else 'cancelled'
            elif node['state']=='running':node['state']='succeeded' if report.get('ok') else 'failed'
        report.update(task_id=row['id'],acb_id=row['id'],conversation_id=row['conversation_id'],state=row['state'],
                      mode='plan' if row['plan_only'] else 'execute',executed=bool(row['started_at']) and not row['plan_only'],operations=operations)
        directory=self.config.root/'var/tasks'/row['id']
        private_write(directory/'operations.json',json.dumps(operations,ensure_ascii=False))
        private_write(directory/'result.json',json.dumps(report,ensure_ascii=False))
        row['_report']=report;row.pop('secret',None);row.pop('_source',None);row.pop('_process',None)
        self.save(row);self.publish('task',row['id'],state=row['state'])
        if clean:self.scheduler.forget_task(row['id'])
        # Bound memory; terminal snapshots/results stay on disk.
        terminal=[r for r in self.records.values() if r['state'] in TERMINAL]
        for old in terminal[:-128]:self.records.pop(old['id'],None);self.jobs.pop(old['id'],None)
    def report(self,key):
        row=self.load(key)
        if row['state'] not in TERMINAL:return {'done':False,'acb':self.view(row),'operations':[op.to_dict() for op in self.scheduler.operations.values() if op.task_id==key]}
        try:report=row.get('_report') or json.loads((self.config.root/'var/tasks'/key/'result.json').read_text())
        except (OSError,ValueError):report={'ok':False,'task_id':key,'state':row['state'],'error':row.get('error')}
        return {'done':True,'acb':self.view(row),'report':report}
    def read_events(self,after=0,conversation_id=None):
        if type(after)is not int or after<0:raise AgenticError('arguments','Invalid event cursor')
        events=[e for e in self.events if e['seq']>after and (conversation_id is None or e.get('conversation_id')==conversation_id)]
        return {'events':events[:100],'cursor':events[min(len(events),100)-1]['seq'] if events else max(after,self.sequence),
                'reset_required':bool(self.events and after and after<self.events[0]['seq']-1)}
    async def shutdown(self):
        keys=[row['id'] for row in self.active()]
        for key in keys:self.cancel(key,'kernel_shutdown')
        if keys:await asyncio.gather(*(self.jobs[key] for key in keys),return_exceptions=True)
    # Maintenance is deliberately exclusive; it is not the script-task admission API.
    def open(self):
        if self.active() or self.maintenance:raise AgenticError('busy','Tasks are active')
        self.maintenance={'id':uuid.uuid4().hex,'secret':new_token()};return self.maintenance
    async def finish_maintenance(self):self.maintenance=None;return []
