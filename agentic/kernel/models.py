"""Shared model-resource broker for all clients, with owned cancellable I/O processes."""
from agentic.kernel.deadlines import bounded
from agentic.kernel.identity import verifying_evidence
import asyncio,json,os,subprocess,time,uuid,hashlib,re
from agentic.kernel.processes import terminate,spawn
from agentic.execution.runtime import python_command
from agentic.sdk.contracts import CONTRACTS
from agentic.sdk.errors import AgenticError

class Models:
    def __init__(self,kernel):self.kernel=kernel;self.requests={}
    def submit_sdk(self,params,owner,options):
        messages=CONTRACTS['llm.chat'].inputs(params)['messages']
        return self.start(messages,owner['session_id'],owner=owner,options=options)['id']

    def finish(self,row):
        if row.get('finished_at') is not None:return
        row['finished_at']=time.time();row['waiting_reason']=None
        row['running_s']=row['finished_at']-row['started_at'] if row.get('started_at') is not None else None
        row['cancellation_s']=row['finished_at']-row['cancel_requested_at'] if row.get('cancel_requested_at') is not None else None
        with (self.kernel.config.root/'var/log/models.jsonl').open('a',encoding='utf-8') as log:
            log.write(json.dumps({k:v for k,v in row.items() if k not in ('job','chunks','result','characters')},ensure_ascii=False)+'\n')
    def start(self,messages,conversation_id,stream=False,json_mode=False,purpose="reply",*,max_tokens=None,owner=None,options=None,backend=None):
        if not isinstance(conversation_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',conversation_id):raise AgenticError('arguments','Invalid model Session')
        if purpose not in {"reply","planning","summary","compaction"}:raise AgenticError("arguments","Invalid model purpose")
        if self.kernel.tasks.maintenance:raise AgenticError('busy','Kernel is reserved for maintenance')
        if len([r for r in self.requests.values() if not r['job'].done()])>=32:raise AgenticError('busy','Model request limit reached')
        messages=CONTRACTS['llm.chat'].inputs({'messages':messages})['messages']
        if len(json.dumps(messages))>512*1024:raise AgenticError('context','Model prompt too large')
        capability=self.kernel.catalog.get('llm.chat')
        usage=capability.usage({'messages':messages})
        key=uuid.uuid4().hex;row={'id':key,'conversation_id':conversation_id,'state':'queued','chunks':[],'characters':0,'result':None,'queue':'model','purpose':purpose,'created_at':time.time(),'waiting_reason':'queue','kind':capability.kind,
            'owner':{'session_id':conversation_id,'acb_id':None,'source':'client_model'},
            'resource_claims':[c.describe() for c in usage.resources]}
        owner = dict(owner or row['owner'])
        row['owner'] = owner
        store=self.kernel.acbs.store if owner.get('agent_epoch') else None
        reservation=key
        recovery_timeout=None
        if store:
            from agentic.execution.acb.ledger import reserve,settle
            image_ids={part['artifact_id'] for m in messages if isinstance(m['content'],list)
                       for part in m['content'] if part.get('type')=='image_artifact'}
            if image_ids:
                with store.connection() as db:
                    owned={r[0] for r in db.execute('SELECT id FROM native_artifacts WHERE acb=?',(owner['acb_id'],))}
                if verifying_evidence() and owner.get('source')=='verification_shadow':
                    if not self.kernel.world or not self.kernel.world.verification_images(owner,image_ids):
                        raise AgenticError('image_artifact','Unbound verification frame')
                elif image_ids-owned:raise AgenticError('image_artifact','Image does not belong to this ACB')
            self.kernel.acbs.check_owner(owner)
            with store.edit(owner['acb_id'],lease=(owner['attempt_id'],owner['agent_epoch'])) as (db,acb):
                causes=[self.kernel.scheduler.operations.get(i) for i in owner.get('causal_operation_ids',())]
                auxiliary=any(op and op.capability=='evidence.bind_targets' for op in causes)
                if (auxiliary and not acb['graph_revision'] and 'perception.compare_instance' in self.kernel.catalog.capabilities
                        and acb['budget']['model_calls'] is not None and acb['budget']['model_calls']-acb['spent']['model_calls']<=2):
                    raise AgenticError('budget_reserved','Remaining calls are reserved for policy and verification; use geometry for this binding')
                if acb['conversation_id']!=conversation_id or owner.get('session_id')!=conversation_id:
                    raise AgenticError('unauthorized','Different ACB model session')
                from agentic.execution.acb.context import measure, shared_messages
                projected=owner.get('source')=='harness'
                if projected:
                    if owner.get('runtime_instance_id')!=acb.get('runtime_instance_id') or not owner.get('runtime_instance_id'):
                        raise AgenticError('stale_attempt','Fenced Harness')
                    if any(v['state']=='unknown' for v in acb.get('model_reservations',{}).values()):
                        raise AgenticError('budget','Outstanding usage reconciliation')
                shared=messages if projected else shared_messages(db,acb,messages,getattr(self.kernel.world,'episode',None),
                                       self.kernel.config.client,max_tokens or 8192,
                                       owner=owner)
                row['shared_context']=shared is not messages
                messages=shared
                size=measure(messages,acb.get('model_reservations',{}).values())
                prompt_bound=size['reservation_input']
                if size['estimated_input']+min(max_tokens or 8192,self.kernel.config.client.get('output_tokens',8192))>self.kernel.config.client.get('context_tokens',64000):
                    raise AgenticError('context','Input and output exceed configured model window',{'model_admission':True,**size})
                max_tokens=min(max_tokens or 8192,acb['budget']['tokens']-acb['spent']['tokens']-prompt_bound)
                if max_tokens<1:raise AgenticError('budget','Insufficient model budget',{'model_admission':True,**size})
                from agentic.kernel.services.physical_evidence import reserve_recovery_model
                recovery_timeout=reserve_recovery_model(store,db,acb,getattr(self.kernel.world,'episode',None),
                    reservation,'verification' if verifying_evidence() else purpose)
                reserve(acb,reservation,prompt_bound,max_tokens).update(size)
                store.event(db,owner['acb_id'],'model.input',dict(owner=owner,messages=messages,reservation=reservation))

        row['prompt_sha256']=hashlib.sha256(json.dumps(messages,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        row['message_count']=len(messages)
        verification = verifying_evidence()
        async def transport(messages):
            process = None
            try:
                row.update(state='running',started_at=time.time(),waiting_reason=None)
                env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','HOME','USERPROFILE','LANG','LC_ALL'}}
                env['PYTHONIOENCODING']='utf-8'
                kwargs={'start_new_session':True} if os.name!='nt' else {'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW}
                process=await spawn(*python_command('agentic.adapters.llm.worker'),stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,cwd=self.kernel.config.root,env=env,limit=2*1024*1024,**kwargs)
                row['pid']=process.pid
                row['request_may_have_been_sent']=True
                process.stdin.write(json.dumps({'root':str(self.kernel.config.root),'backend':backend,
                    'root_plan':bool(owner and owner.get('harness_role')=='root' and
                                     owner.get('runtime_instance_id') and purpose=='planning' and json_mode),'messages':messages,'stream':bool(stream),'json_mode':bool(json_mode),'max_tokens':max_tokens,'verification':verification}).encode());await process.stdin.drain();process.stdin.close()
                async def receive():
                    while True:
                        line=await process.stdout.readline()
                        if not line:break
                        event=json.loads(line)
                        if 'delta'in event:
                            row['characters']+=len(event['delta'])
                            if row['characters']>1024*1024:raise AgenticError('result_size','Model output too large')
                            row['chunks'].append(event['delta'])
                        if 'result'in event:row['result']=event['result']
                        if 'error'in event:raise AgenticError(**event['error'])
                    await process.wait()
                    if process.returncode or row['result'] is None:raise AgenticError('llm_transport','Model process failed')
                await bounded(receive(),None if verification else self.kernel.config.llm_timeout+5)
                return row['result']
            finally:
                await terminate(process)

        scheduler = self.kernel.scheduler
        options=dict(options or {})
        if not verification and options.get('timeout') is None:
            options['timeout']=self.kernel.config.llm_timeout+10
        if recovery_timeout:
            options['timeout']=min(options.get('timeout') or recovery_timeout,recovery_timeout)
        try:
            key=scheduler.submit(owner.get('acb_id') or 'model:'+key,'llm.chat',{'messages':messages},
                                 owner=owner,transport=transport,**options)
        except BaseException:
            if store:
                with store.edit(owner['acb_id']) as (_,acb):
                    settle(acb,reservation,0,sent=False)
            raise
        row['id'] = key
        self.requests[key] = row
        row['job'] = scheduler.jobs[key]
        guard=None
        if recovery_timeout:
            guard=asyncio.get_running_loop().call_later(recovery_timeout,self.cancel,key)
        def completed(job):
            if guard:guard.cancel()
            op = scheduler.operations[key]
            if job.cancelled() and op.finished_at is None:
                op.state = 'cancelled'
                op.error = {'code':'cancelled','message':'Model request cancelled before dispatch'}
                op.finished_at = time.time()
                scheduler.events[key].set()
                scheduler.record(op)
            row.update(state=op.state,error=op.error,result=op.result,
                       started_at=op.started_at,queue_wait_s=op.queue_wait_s)
            if store:
                with store.edit(owner['acb_id']) as (db,acb):
                    usage=((op.result or {}).get('usage') or {}).get('total_tokens')
                    counts=(op.result or {}).get('usage') or {}
                    acb['model_reservations'][reservation].update({k:counts[k] for k in ('prompt_tokens','completion_tokens') if type(counts.get(k)) is int})
                    settle(acb,reservation,usage,sent=row.get('request_may_have_been_sent',False))
                    store.event(db,owner['acb_id'],'model.output',dict(operation_id=op.id,reply=op.result,
                                error=op.error,reservation=reservation))
            self.finish(row)
        row['job'].add_done_callback(completed)
        terminal=[r for r in self.requests.values() if r['job'].done()]
        for old in terminal[:-128]:self.requests.pop(old['id'],None)
        return {'id':key}
    def get(self,key,after=0):
        row=self.requests.get(key)
        if not row:raise AgenticError('not_found','Model request unavailable')
        if type(after)is not int or after<0:raise AgenticError('arguments','Invalid model cursor')
        op=self.kernel.scheduler.operations.get(key)
        if op and row['state'] in ('running','queued'):
            row.update(waiting_reason=op.waiting_reason,queue_wait_s=op.queue_wait_s)
        chunks=row['chunks'][after:after+100]
        return {'state':row['state'],'chunks':chunks,'cursor':after+len(chunks),'result':row['result'],'error':row.get('error'),**{k:row.get(k) for k in ('queue','purpose','created_at','started_at','finished_at','waiting_reason','queue_wait_s','owner','kind','resource_claims','running_s','cancellation_s')}}
    def cancel(self,key):
        row=self.requests.get(key)
        if row and row['state'] in ('queued','running'):
            row['state']='cancelling';row['cancel_requested_at']=time.time();row['job'].cancel()
            if not row.get('pid'):row.update(state='cancelled',error={'code':'cancelled','message':'Model request cancelled'})
        return {'cancelling':bool(row)}
    async def stop_conversation(self,conversation_id):
        rows=[r for r in self.requests.values() if r['conversation_id']==conversation_id and not r['job'].done()]
        for row in rows:self.cancel(row['id'])
        pending=set()
        if rows:_,pending=await asyncio.wait([r['job'] for r in rows],timeout=self.kernel.config.kernel.get('cleanup_timeout',8))
        if pending:self.kernel.scheduler.resources.quarantine(['llm'],'Model transport cancellation not acknowledged')
        return not pending
    async def stop(self):
        for key in list(self.requests):self.cancel(key)
        await asyncio.gather(*(r['job'] for r in self.requests.values()),return_exceptions=True)
