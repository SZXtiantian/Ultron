"""Shared model-resource broker for all clients, with owned cancellable I/O processes."""
import asyncio,json,os,subprocess,time,uuid
from agentic.kernel.processes import terminate
from agentic.execution.runtime import python_command
from agentic.sdk.contracts import CONTRACTS
from agentic.sdk.errors import AgenticError

class Models:
    def __init__(self,kernel):self.kernel=kernel;self.requests={}
    def start(self,messages,conversation_id,stream=False,json_mode=False):
        if self.kernel.tasks.maintenance:raise AgenticError('busy','Kernel is reserved for maintenance')
        if len([r for r in self.requests.values() if r['state'] in ('queued','running')])>=32:raise AgenticError('busy','Model request limit reached')
        messages=CONTRACTS['llm.chat'].inputs({'messages':messages})['messages']
        if len(json.dumps(messages))>512*1024:raise AgenticError('context','Model prompt too large')
        key=uuid.uuid4().hex;row={'id':key,'conversation_id':conversation_id,'state':'queued','chunks':[],'characters':0,'result':None}
        self.requests[key]=row
        async def run():
            process=None
            try:
                async with self.kernel.scheduler.resources.acquire(['llm'],owner='model:'+key,group=conversation_id):
                    try:
                        row['state']='running'
                        env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','HOME','USERPROFILE','LANG','LC_ALL'}}
                        env['PYTHONIOENCODING']='utf-8'
                        kwargs={'start_new_session':True} if os.name!='nt' else {'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW}
                        process=await asyncio.create_subprocess_exec(*python_command('agentic.adapters.llm.worker'),stdin=asyncio.subprocess.PIPE,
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
                        await asyncio.wait_for(receive(),self.kernel.config.llm_timeout+5)
                        row['state']='succeeded'
                    finally:await terminate(process)
            except asyncio.CancelledError:row.update(state='cancelled',error={'code':'cancelled','message':'Model generation stopped locally'})
            except AgenticError as error:row.update(state='failed',error=error.to_dict())
            except Exception:row.update(state='failed',error={'code':'llm_transport','message':'Model process failed or timed out'})
            finally:
                await terminate(process);row['finished_at']=time.time()
                # Keep resources until actual local I/O process has exited (the async with above must cover this).
        row['job']=asyncio.create_task(run())
        terminal=[r for r in self.requests.values() if r['state'] not in ('queued','running')]
        for old in terminal[:-128]:self.requests.pop(old['id'],None)
        return {'id':key}
    def get(self,key,after=0):
        row=self.requests.get(key)
        if not row:raise AgenticError('not_found','Model request unavailable')
        if type(after)is not int or after<0:raise AgenticError('arguments','Invalid model cursor')
        chunks=row['chunks'][after:after+100]
        return {'state':row['state'],'chunks':chunks,'cursor':after+len(chunks),'result':row['result'],'error':row.get('error')}
    def cancel(self,key):
        row=self.requests.get(key)
        if row and row['state'] in ('queued','running'):
            row['state']='cancelling';row['job'].cancel()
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
