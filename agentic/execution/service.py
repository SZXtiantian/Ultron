"""Private JSONL pipe for the TUI; models never receive this control channel."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import threading
import uuid

from agentic.config import Config, private_write
from agentic.sdk.errors import AgenticError
from agentic.execution.apps import Apps, skills
from agentic.execution.policy import validate
from agentic.execution.runtime import connect, task
from agentic.protocol.transport import Transport
from agentic.adapters.llm.completions import Completions


def identifier(value):
    return isinstance(value,str) and len(value)==32 and all(c in '0123456789abcdef' for c in value)


class Service:
    def __init__(self, config, emit):
        self.config,self.emit=config,emit
        self.mode='chat';self.active=None;self.turns={};self.approvals={}
        self.model_lock=asyncio.Lock()

    async def dispatch(self, method, params, request_id):
        root=self.config.root
        if method=='initialize':
            return {'client':self.config.client,'model':self.config.llm.get('model',''),'backend':self.config.robot.get('backend','mock')}
        if method=='set_mode':
            if self.active:raise AgenticError('busy','A task is still running')
            if params.get('mode') not in {'chat','task'}:raise AgenticError('mode','Invalid mode')
            self.mode=params['mode'];return {'mode':self.mode}
        if method=='model':
            messages=params.get('messages')
            if not isinstance(messages,list) or not 0<len(messages)<=64 or any(not isinstance(m,dict) or set(m)!={'role','content'} or m['role'] not in {'system','user','assistant'} or not isinstance(m['content'],str) for m in messages):
                raise AgenticError('messages','Invalid model messages')
            if len(json.dumps(messages,ensure_ascii=False))>512*1024:raise AgenticError('context','Model context is too large')
            async with self.model_lock:
                callback=(lambda text:self.emit({'event':'delta','request_id':request_id,'text':text})) if params.get('stream') else None
                result=await asyncio.to_thread(Completions(self.config)._request,messages,callback,
                       json_mode=params.get('json_mode') is True and self.config.llm.get('json_mode',True))
                turn_id=params.get('turn_id')
                if params.get('purpose')=='planning' and identifier(turn_id) and turn_id in self.turns:
                    private_write(root/'var/tasks'/turn_id/'model.txt',result['content'])
                    private_write(root/'var/tasks'/turn_id/'model.json',json.dumps({'model':result.get('model'),
                         'finish_reason':result.get('finish_reason'),'usage':result.get('usage',{}),
                         'characters':len(result['content']),'non_whitespace':len(result['content'].strip()),
                         'json_mode':params.get('json_mode') is True and self.config.llm.get('json_mode',True)},ensure_ascii=False))
                    if isinstance(params.get('request'),str):private_write(root/'var/tasks'/turn_id/'request.txt',params['request'])
                return result
        if method=='catalog':
            endpoint=await connect(self.config,start=True)
            return {'capabilities':await Transport(endpoint).request('catalog'),'apps':Apps(root,None).catalog(),'skills':skills(root)}
        if method=='knowledge':
            # Metadata only: never start the Kernel, probe ROS or submit an SDK call.
            try:
                endpoint=await connect(self.config,start=False)
                capabilities=await Transport(endpoint).request('catalog')
                source='running_kernel'
            except AgenticError:
                from agentic.kernel.runtime import Kernel
                capabilities=Kernel(self.config).catalog.describe()
                source='configured_backend'
            return {'capabilities':capabilities,'apps':Apps(root,None).catalog(),'skills':skills(root),
                    'source':source,'backend':self.config.robot.get('backend','mock')}
        if method=='begin_turn':
            if self.active:raise AgenticError('busy','A task is still running')
            key=uuid.uuid4().hex
            self.turns={key:{'mode':self.mode,'used':False}}
            return {'turn_id':key,'mode':self.mode}
        if method=='validate':
            source=params.get('source');turn_id=params.get('turn_id');directory=None
            if turn_id in self.turns and identifier(turn_id) and isinstance(source,str) and len(source.encode())<=64*1024:
                directory=root/'var/tasks'/turn_id
                private_write(directory/'policy.py',source)
                if isinstance(params.get('request'),str):private_write(directory/'request.txt',params['request'])
            try:validate(source)
            except AgenticError as error:
                if directory:private_write(directory/'validation.json',json.dumps({'stage':'rejected','executed':False,'error':{'code':error.code,'message':error.message}},ensure_ascii=False))
                raise
            if directory:private_write(directory/'validation.json',json.dumps({'stage':'prepared','executed':False}))
            return {'valid':True,'draft_id':turn_id if directory else None}
        if method=='task':
            turn_id=params.get('turn_id');turn=self.turns.get(turn_id)
            if self.mode!='task' or not turn or turn['mode']!='task':raise AgenticError('mode','Task execution is unavailable in chat mode')
            if turn['used']:raise AgenticError('duplicate','This user turn already submitted its task; no automatic retry')
            if self.active:raise AgenticError('busy','A task is still running')
            source=params.get('source');validate(source)
            ledger=root/'var/data/requests'/f'{turn_id}.json'
            ledger.parent.mkdir(parents=True,exist_ok=True)
            try:
                fd=os.open(ledger,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            except FileExistsError:raise AgenticError('duplicate','Task submission already recorded') from None
            with os.fdopen(fd,'w') as stream:json.dump({'state':'submitted','turn_id':turn_id},stream)
            turn['used']=True;self.active=turn_id
            async def progress(operation):self.emit({'event':'operation','request_id':request_id,'operation':operation})
            async def approve(operation):
                future=asyncio.get_running_loop().create_future();self.approvals[operation['id']]=future
                self.emit({'event':'approval','request_id':request_id,'operation':operation})
                try:return await asyncio.wait_for(future,110)
                except asyncio.TimeoutError:return False
                finally:self.approvals.pop(operation['id'],None)
            try:
                report=await task(self.config,request=params.get('request'),script=source,
                         plan_only=bool(params.get('plan_only',False)),approve=approve,progress=progress)
                turn['task_id']=report['task_id']
                draft=root/'var/tasks'/turn_id/'validation.json'
                if draft.exists():private_write(draft,json.dumps({'stage':'submitted','execution_task_id':report['task_id'],'executed':report.get('executed',False)}))
                private_write(ledger,json.dumps({'state':'finished','task_id':report['task_id'],'ok':report['ok']}))
                return report
            finally:self.active=None
        if method=='approve':
            op=params.get('operation_id');future=self.approvals.get(op)
            if future is None or future.done():raise AgenticError('approval','This action is no longer awaiting approval')
            if not isinstance(params.get('allow'),bool):raise AgenticError('approval','Expected a boolean decision')
            future.set_result(params['allow']);return {'recorded':True}
        if method=='save_reply':
            turn=self.turns.get(params.get('turn_id'),{})
            task_id=turn.get('task_id')
            text=params.get('text')
            if not identifier(task_id) or not isinstance(text,str) or len(text)>64000:raise AgenticError('reply','Invalid task reply')
            private_write(root/'var/tasks'/task_id/'reply.txt',text);return {'saved':True}
        if method=='context':
            path=root/'var/context/current.json'
            if 'value' in params:
                value=params['value']
                if not isinstance(value,dict) or len(json.dumps(value))>512*1024:raise AgenticError('context','Invalid context')
                private_write(path,json.dumps(value,ensure_ascii=False))
                return {'saved':True}
            if path.exists():
                try:return json.loads(path.read_text(encoding='utf-8'))
                except ValueError:pass
            return {'summary':'','messages':[]}
        raise AgenticError('method','Unknown client method')


async def serve(root):
    lock=threading.Lock()
    def emit(value):
        with lock:
            print(json.dumps(value,ensure_ascii=False),flush=True)
    service=Service(Config(root),emit);jobs=set()
    async def handle(value):
        key=value.get('id')
        try:
            result=await service.dispatch(value.get('method'),value.get('params',{}),key)
            emit({'id':key,'ok':True,'result':result})
        except AgenticError as error:emit({'id':key,'ok':False,'error':error.to_dict()})
        except Exception:emit({'id':key,'ok':False,'error':{'code':'client_service','message':'Client service failed; check configuration'}})
    try:
        while True:
            line=await asyncio.to_thread(sys.stdin.buffer.readline,1024*1024+1)
            if not line:break
            if len(line)>1024*1024:break
            try:value=json.loads(line)
            except ValueError:continue
            if not isinstance(value,dict) or not isinstance(value.get('params',{}),dict):continue
            job=asyncio.create_task(handle(value));jobs.add(job);job.add_done_callback(jobs.discard)
    finally:
        for future in service.approvals.values():
            if not future.done():future.set_result(False)
        for job in jobs:job.cancel()
        if jobs:await asyncio.gather(*jobs,return_exceptions=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True)
    asyncio.run(serve(parser.parse_args().root))

if __name__=='__main__':main()
