"""Shared model-resource broker for all clients, with owned cancellable I/O processes."""
from agentic.kernel.deadlines import bounded
import asyncio,json,os,subprocess,time,uuid,hashlib,re
from agentic.kernel.processes import terminate,spawn
from agentic.execution.runtime import python_command
from agentic.sdk.contracts import CONTRACTS
from agentic.sdk.errors import AgenticError

class Models:
    def __init__(self,kernel):self.kernel=kernel;self.requests={}
    def finish(self,row):
        if row.get('finished_at') is not None:return
        row['finished_at']=time.time();row['waiting_reason']=None
        row['running_s']=row['finished_at']-row['started_at'] if row.get('started_at') is not None else None
        row['cancellation_s']=row['finished_at']-row['cancel_requested_at'] if row.get('cancel_requested_at') is not None else None
        with (self.kernel.config.root/'var/log/models.jsonl').open('a',encoding='utf-8') as log:
            log.write(json.dumps({k:v for k,v in row.items() if k not in ('job','chunks','result','characters')},ensure_ascii=False)+'\n')
    def start(self,messages,conversation_id,stream=False,json_mode=False,purpose="reply"):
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
        row['prompt_sha256']=hashlib.sha256(json.dumps(messages,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        row['message_count']=len(messages)
        self.requests[key]=row
        async def run():
            process=None
            try:
                def waiting(reason):row['waiting_reason']=reason
                async with self.kernel.scheduler.admission.acquire(usage.resources,owner='model:'+key,group=conversation_id,
                    queue=capability.queue,key=key,on_wait=waiting,kind=capability.kind,source='client_model',
                    wait_timeout=self.kernel.config.kernel.get('queue_timeout',300)):
                    try:
                        row.update(state='running',started_at=time.time(),waiting_reason=None)
                        row['queue_wait_s']=row['started_at']-row['created_at']
                        env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','HOME','USERPROFILE','LANG','LC_ALL'}}
                        env['PYTHONIOENCODING']='utf-8'
                        kwargs={'start_new_session':True} if os.name!='nt' else {'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW}
                        process=await spawn(*python_command('agentic.adapters.llm.worker'),stdin=asyncio.subprocess.PIPE,
                            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,cwd=self.kernel.config.root,env=env,limit=2*1024*1024,**kwargs)
                        row['pid']=process.pid
                        process.stdin.write(json.dumps({'root':str(self.kernel.config.root),'messages':messages,'stream':bool(stream),'json_mode':bool(json_mode)}).encode());await process.stdin.drain();process.stdin.close()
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
                        await bounded(receive(),self.kernel.config.llm_timeout+5)
                        row['state']='succeeded'
                    finally:await terminate(process)
            except asyncio.CancelledError:row.update(state='cancelled',error={'code':'cancelled','message':'Model generation stopped locally'})
            except AgenticError as error:row.update(state='failed',error=error.to_dict())
            except Exception:row.update(state='failed',error={'code':'llm_transport','message':'Model process failed or timed out'})
            finally:
                await terminate(process);self.finish(row)
        row['job']=asyncio.create_task(run())
        def completed(job):
            # Cancellation before the coroutine's first turn never enters its finally.
            if job.cancelled():row.update(state='cancelled',error={'code':'cancelled','message':'Model request cancelled'})
            self.finish(row)
        row['job'].add_done_callback(completed)
        terminal=[r for r in self.requests.values() if r['job'].done()]
        for old in terminal[:-128]:self.requests.pop(old['id'],None)
        return {'id':key}
    def get(self,key,after=0):
        row=self.requests.get(key)
        if not row:raise AgenticError('not_found','Model request unavailable')
        if type(after)is not int or after<0:raise AgenticError('arguments','Invalid model cursor')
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
