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
    def __init__(self,config,emit):
        self.config,self.emit=config,emit
        self.turns={};self.model_jobs={};self.approvals={}
    def conversation(self,params):
        import re
        key=params.get('conversation_id','default')
        if not isinstance(key,str) or not re.fullmatch('[A-Za-z0-9_-]{1,64}',key):raise AgenticError('conversation','Invalid conversation ID')
        directory=self.config.root/'var/conversations'/key
        directory.mkdir(parents=True,exist_ok=True)
        return key,directory
    async def admin(self):return Transport(await connect(self.config,start=True))
    async def dispatch(self,method,params,request_id):
        root=self.config.root;conversation,directory=self.conversation(params)
        if method=='initialize':
            return {'client':{**self.config.client,'default_mode':(directory/'mode.txt').read_text() if (directory/'mode.txt').exists() else self.config.client.get('default_mode','chat')},'model':self.config.llm.get('model',''),'backend':self.config.robot.get('backend','mock'),'conversation_id':conversation}
        if method=='sessions':
            result=[]
            for path in sorted((root/'var/conversations').glob('*/meta.json')):
                try:result.append(json.loads(path.read_text()))
                except (ValueError,OSError):continue
            return result
        if method=='create_session':
            key=uuid.uuid4().hex
            title=params.get('title','新对话')
            if not isinstance(title,str) or len(title)>128:raise AgenticError('conversation','Invalid title')
            private_write(root/'var/conversations'/key/'meta.json',json.dumps({'id':key,'title':title},ensure_ascii=False))
            return {'id':key,'title':title}
        meta=directory/'meta.json'
        if not meta.exists():private_write(meta,json.dumps({'id':conversation,'title':'默认对话' if conversation=='default' else '对话'}))
        if method=='set_mode':
            if params.get('mode') not in {'chat','task'}:raise AgenticError('mode','Invalid mode')
            private_write(directory/'mode.txt',params['mode']);return {'mode':params['mode']}
        if method=='model':
            turn_id=params.get('turn_id')
            if turn_id and (turn_id not in self.turns or self.turns[turn_id].get('cancelled')):raise AgenticError('cancelled','Planning generation was superseded')
            admin=await self.admin()
            if turn_id and self.turns[turn_id].get('cancelled'):raise AgenticError('cancelled','Generation superseded')
            created=await admin.request('model_start',messages=params.get('messages'),conversation_id=conversation,
                conversation_epoch=self.turns.get(turn_id,{}).get('epoch'),stream=bool(params.get('stream')),json_mode=params.get('json_mode') is True and self.config.llm.get('json_mode',True))
            model_id=created['id'];cursor=0;job_key=(conversation,turn_id or str(request_id));self.model_jobs[job_key]=asyncio.current_task()
            try:
                if turn_id and self.turns[turn_id].get('cancelled'):raise asyncio.CancelledError
                while True:
                    reply=await admin.request('model_status',model_id=model_id,after=cursor)
                    cursor=reply['cursor']
                    for text in reply['chunks']:self.emit({'event':'delta','request_id':request_id,'conversation_id':conversation,'turn_id':turn_id,'text':text})
                    if reply['state'] not in ('queued','running'):
                        if reply['state']!='succeeded':raise AgenticError(**(reply['error'] or {'code':'cancelled','message':'Model request stopped'}))
                        result=reply['result'];break
                    await asyncio.sleep(.05)
                if turn_id and self.turns[turn_id].get('cancelled'):raise AgenticError('cancelled','Stale model response discarded')
                if params.get('purpose')=='planning' and turn_id in self.turns:
                    private_write(root/'var/tasks'/turn_id/'model.txt',result['content'])
                    private_write(root/'var/tasks'/turn_id/'model.json',json.dumps({k:result.get(k) for k in ('model','usage','finish_reason')},ensure_ascii=False))
                return result
            except asyncio.CancelledError:
                await admin.request('model_cancel',model_id=model_id)
                raise AgenticError('cancelled','Generation cancelled; stale response cannot be submitted') from None
            finally:
                self.model_jobs.pop(job_key,None)
                if 'result' not in locals():await admin.request('model_cancel',model_id=model_id)
        if method in ('cancel_planning','stop_conversation'):
            turn_id=params.get('turn_id')
            for key,turn in self.turns.items():
                if turn['conversation_id']==conversation and (not turn_id or key==turn_id):turn['cancelled']=True
            for (owner,key),job in list(self.model_jobs.items()):
                if owner==conversation and (not turn_id or key==turn_id):job.cancel()
            if method=='stop_conversation':return await (await self.admin()).request('stop_conversation',conversation_id=conversation)
            return {'cancelled':True}
        if method in ('catalog','knowledge'):
            if method=='catalog':
                capabilities=await (await self.admin()).request('catalog');source='running_kernel'
            else:
                try:capabilities=await Transport(await connect(self.config,start=False)).request('catalog');source='running_kernel'
                except AgenticError:
                    from agentic.kernel.bootstrap import Components
                    capabilities=Components(self.config).catalog.describe();source='configured_backend'
            return {'capabilities':capabilities,'apps':Apps(root,None).catalog(),'skills':skills(root),'source':source,'backend':self.config.robot.get('backend','mock')}
        if method=='begin_turn':
            key=uuid.uuid4().hex
            mode=(directory/'mode.txt').read_text() if (directory/'mode.txt').exists() else self.config.client.get('default_mode','chat')
            epoch=(await (await self.admin()).request('conversation_epoch',conversation_id=conversation))['epoch']
            self.turns[key]={'epoch':epoch,'mode':mode,'used':False,'conversation_id':conversation,'cancelled':False}
            # Inactive draft metadata is bounded; submitted task state belongs to the Kernel.
            if len(self.turns)>512:
                for old in list(self.turns)[:-256]:self.turns.pop(old,None)
            return {'turn_id':key,'mode':mode}
        if method in ('validate','task'):
            turn_id=params.get('turn_id');turn=self.turns.get(turn_id)
            if not turn or turn['conversation_id']!=conversation or turn.get('cancelled'):raise AgenticError('cancelled','Draft is invalid or superseded')
            if turn['mode']!='task':raise AgenticError('mode','Task submission unavailable in chat mode')
            source=params.get('source');target=root/'var/tasks'/turn_id
            if isinstance(source,str) and len(source.encode())<=64*1024:private_write(target/'policy.py',source)
            if isinstance(params.get('request'),str):private_write(target/'request.txt',params['request'])
            try:validate(source)
            except AgenticError as error:
                private_write(target/'validation.json',json.dumps({'stage':'rejected','executed':False,'error':error.to_dict()}));raise
            if method=='validate':
                private_write(target/'validation.json',json.dumps({'stage':'prepared','executed':False}));return {'valid':True,'draft_id':turn_id}
            if turn['used']:raise AgenticError('duplicate','This draft has already been submitted')
            admin=await self.admin()
            if turn.get('cancelled'):raise AgenticError('cancelled','Draft superseded before submission')
            turn['used']=True
            acb=await admin.request('submit_task',source=source,request=params.get('request'),request_id=turn_id,conversation_id=conversation,
                conversation_epoch=turn['epoch'],plan_only=bool(params.get('plan_only')),after=params.get('after',[]),replace=params.get('replace'))
            turn['task_id']=acb['id']
            self.emit({'event':'submitted','conversation_id':conversation,'turn_id':turn_id,'acb':acb})
            private_write(target/'validation.json',json.dumps({'stage':'submitted','execution_task_id':acb['id']}))
            async def progress(op):self.emit({'event':'operation','conversation_id':conversation,'turn_id':turn_id,'acb_id':acb['id'],'operation':op})
            async def approve(op):
                future=asyncio.get_running_loop().create_future();self.approvals[op['id']]=(future,acb['id'])
                self.emit({'event':'approval','conversation_id':conversation,'acb_id':acb['id'],'operation':op})
                try:return await asyncio.wait_for(future,110)
                except asyncio.TimeoutError:return False
                finally:self.approvals.pop(op['id'],None)
            from agentic.execution.runtime import follow
            return await follow(admin,acb['id'],progress=progress,approve=approve)
        if method=='approve':
            op=params.get('operation_id');allow=params.get('allow')
            if not isinstance(allow,bool):raise AgenticError('approval','Expected boolean decision')
            pending=self.approvals.get(op)
            if pending:
                status=await (await self.admin()).request('task_status',acb_id=pending[1])
                if status['acb']['conversation_id']!=conversation:raise AgenticError('unauthorized','Approval belongs to another conversation')
                if not pending[0].done():pending[0].set_result(allow)
                return {'recorded':True}
            return await (await self.admin()).request('approve_operation',acb_id=params.get('acb_id'),id=op,allow=allow)
        if method in ('tasks','task_status','cancel_task','events','resources'):
            admin=await self.admin()
            if method=='tasks':return await admin.request('tasks',conversation_id=conversation if not params.get('all') else None)
            if method=='events':return await admin.request('events',after=params.get('after',0),conversation_id=conversation,latest=bool(params.get('latest')))
            if method=='resources':return await admin.request('resources')
            row=await admin.request('task_status',acb_id=params.get('acb_id'))
            if row['acb']['conversation_id']!=conversation:raise AgenticError('unauthorized','Task belongs to another conversation')
            if method=='task_status':return row
            return await admin.request('cancel_task',acb_id=params.get('acb_id'))
        if method=='save_reply':
            turn=self.turns.get(params.get('turn_id'),{});key=turn.get('task_id');text=params.get('text')
            if not identifier(key) or not isinstance(text,str) or len(text)>64000:raise AgenticError('reply','Invalid reply')
            private_write(root/'var/tasks'/key/'reply.txt',text);return {'saved':True}
        if method=='context':
            path=directory/'context.json'
            if 'value'in params:
                value=params['value']
                if not isinstance(value,dict) or len(json.dumps(value))>2*1024*1024:raise AgenticError('context','Invalid context')
                private_write(path,json.dumps(value,ensure_ascii=False));return {'saved':True}
            legacy=root/'var/context/current.json'
            source=path if path.exists() else legacy if conversation=='default' else path
            try:return json.loads(source.read_text(encoding='utf-8'))
            except (OSError,ValueError):return {'summary':'','messages':[]}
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
