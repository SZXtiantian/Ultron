"""Loopback RPC and authentication; delegates task and operation ownership."""
from agentic.kernel.deadlines import bounded
import asyncio
import hmac
import json
import os
import time
import re
from agentic.sdk.errors import AgenticError
from agentic.protocol.codec import MAX_MESSAGE,encode

class Gateway:
    def __init__(self,kernel):self.kernel=kernel

    def authenticate(self,payload):
        supplied=payload.get('token','')
        if isinstance(supplied,str) and hmac.compare_digest(supplied,self.kernel.token):return True
        row=self.kernel.tasks.records.get(payload.get('task_id'),{})
        if (isinstance(supplied,str) and row.get('secret') and
            hmac.compare_digest(supplied,row['secret']) and
            hmac.compare_digest(str(payload.get('task_secret','')),row['secret'])):return False
        raise AgenticError('unauthorized','Invalid or revoked task credential')

    async def dispatch(self,payload):
        delegation=self.kernel.discovery.delegations.get(payload.get('task_id'))
        if delegation:
            secret,transport=delegation
            if not all(isinstance(payload.get(k),str) and hmac.compare_digest(payload[k],secret) for k in ('task_secret','token')):
                raise AgenticError('unauthorized','Invalid App delegation')
            return await transport.request(payload['method'],**{k:v for k,v in payload.items() if k not in ('method','token','task_id','task_secret')})
        admin=self.authenticate(payload);method=payload.get('method');tasks=self.kernel.tasks
        from agentic.execution.acb.contracts import REQUESTS
        if method in REQUESTS:
            if not admin:
                raise AgenticError('unauthorized','ACB management requires administrative credentials')
            return await self.kernel.acbs.dispatch(method,{k:v for k,v in payload.items() if k not in ('method','token')})
        if method=='health':return {'ready':True,'protocol_version':2,'backend':self.kernel.config.robot.get('backend','mock'),
                                    'pid':os.getpid(),'active_tasks':len(tasks.active()),'active_models':sum(not r['job'].done() for r in self.kernel.models.requests.values())}
        if method=='catalog':return self.kernel.catalog.describe()
        if method in {'shutdown','open_task','submit_task','tasks','task_status','cancel_task','stop_conversation','events','resources','approve_operation','model_start','model_status','model_cancel','reset_resource','conversation_epoch','memory_search'}:
            if not admin:raise AgenticError('unauthorized','Administrative client operation required')
            if method=='memory_search':
                from agentic.kernel.identity import identity
                params=self.kernel.catalog.get('memory.search').validate({'query':payload.get('query'),'limit':payload.get('limit',3)})
                owner=payload.get('conversation_id')
                if not isinstance(owner,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',owner):raise AgenticError('arguments','Invalid conversation identity')
                scheduler=self.kernel.scheduler
                import uuid
                key='memory:'+uuid.uuid4().hex
                ident=scheduler.submit(key,'memory.search',params,owner={'session_id':owner,'acb_id':None,'source':'client_memory'})
                try:
                    await scheduler.events[ident].wait()
                    op=scheduler.get(key,ident)
                    if op['state']!='succeeded':raise AgenticError(**op['error'])
                    return op['result']
                finally:
                    await scheduler.close_task(key)
                    scheduler.forget_task(key)
            if method=='conversation_epoch':return {'epoch':tasks.epoch_for(payload.get('conversation_id'))}
            if method=='model_start' and payload.get('conversation_epoch') is not None and payload['conversation_epoch']!=tasks.epoch_for(payload.get('conversation_id')):raise AgenticError('cancelled','Stale conversation generation')
            if method=='model_start':return self.kernel.models.start(payload.get('messages'),payload.get('conversation_id','cli'),payload.get('stream',False),payload.get('json_mode',False),payload.get('purpose','reply'))
            if method=='model_status':return self.kernel.models.get(payload.get('model_id'),payload.get('after',0))
            if method=='model_cancel':return self.kernel.models.cancel(payload.get('model_id'))
            if method=='shutdown':
                if tasks.active() or self.kernel.scheduler.resources.held or any(not r['job'].done() for r in self.kernel.models.requests.values()):raise AgenticError('busy','Stop active tasks and wait for cleanup before shutting down')
                self.kernel.stop_requested.set();return {'stopping':True}
            if method=='approve_operation':
                row=tasks.load(payload.get('acb_id'))
                if row['state']!='running':raise AgenticError('task_expired','Task stopped')
                self.kernel.scheduler.approve(row['id'],payload.get('id'),payload.get('allow'));return {'recorded':True}
            if method=='open_task':
                if self.kernel.scheduler.resources.held or any(not r['job'].done() for r in self.kernel.models.requests.values()):raise AgenticError('busy','Backends or models are still active')
                return tasks.open()
            if method=='submit_task':
                return tasks.submit(payload.get('source'),conversation_id=payload.get('conversation_id','cli'),
                    request_id=payload.get('request_id'),request=payload.get('request'),plan_only=payload.get('plan_only',False),
                    after=payload.get('after'),replace=payload.get('replace'),conversation_epoch=payload.get('conversation_epoch'))
            if method=='tasks':return tasks.list(payload.get('conversation_id'))
            if method=='task_status':return tasks.report(payload.get('acb_id'))
            if method=='cancel_task':return tasks.cancel(payload.get('acb_id'))
            if method=='stop_conversation':
                from agentic.execution.acb.contracts import TERMINAL
                result=tasks.stop_conversation(payload.get('conversation_id'))
                for parent in self.kernel.acbs.store.list(payload.get('conversation_id')):
                    if parent['status'] not in TERMINAL:
                        await self.kernel.acbs.dispatch('acb_cancel',{'acb_id':parent['acb_id']})
                result['model_cleanup_complete']=await self.kernel.models.stop_conversation(payload.get('conversation_id'))
                return result
            if method=='events' and payload.get('latest'):return {'events':[],'cursor':tasks.sequence,'reset_required':False}
            if method=='events':return tasks.read_events(payload.get('after',0),payload.get('conversation_id'))
            if method=='reset_resource':
                name=payload.get('name');resource=self.kernel.scheduler.resources
                if payload.get('acknowledgement')!='VERIFIED_STOPPED':raise AgenticError('verification_required','Explicit operator verification is required')
                if resource.held.get(name):raise AgenticError('busy','Backend still holds this resource')
                if name not in resource.quarantined:raise AgenticError('not_found','Resource is not quarantined')
                del resource.quarantined[name]
                if resource.on_change:resource.on_change()
                return {'released':name,'operator_verified':True}
            if method=='resources':
                result=self.kernel.scheduler.resources.snapshot()
                for name,row in result['queues'].items():
                    row['enabled']=any(c.queue==name for c in self.kernel.catalog.capabilities.values())
                return result
        if method=='close_task' and admin and tasks.maintenance:
            return {'closed':True,'operations':await tasks.finish_maintenance()}
        task_id=payload.get('task_id');row=tasks.records.get(task_id)
        if not row or (admin and not hmac.compare_digest(str(payload.get('task_secret','')),row.get('secret','!'))):
            raise AgenticError('task_expired','Task is unavailable or credential is invalid')
        if row['state']!='running':raise AgenticError('task_expired','Task is not running; new submissions are revoked')
        if method=='begin_scope':return await tasks.begin_scope(task_id,payload.get('app_id'),payload.get('scope_name'))
        if method=='scope_status':return tasks.scope_status(task_id,payload.get('scope_id'))
        if method=='end_scope':await tasks.end_scope(task_id,payload.get('scope_id'));return {'released':True}
        if method=='trace':tasks.trace(task_id,payload.get('node_id'),payload.get('state'),payload.get('value'));return {'recorded':True}
        if method=='submit':
            marker=self.kernel.config.root/'var/data/acb/managed'/row['conversation_id']/row['request_id']
            if marker.is_file():
                from agentic.execution.acb.reconciliation import READ_ONLY
                name=payload.get('capability')
                if name=='llm.chat' or (marker.read_text()=='observe' and name not in READ_ONLY):
                    raise AgenticError('acb_contract','Capability outside the parent execution budget or observation contract')
            node=payload.get('source_node')
            if node is not None and not any(n['id']==node and n['state']=='running' for n in row['graph']['nodes']):raise AgenticError('graph_state','SDK call does not belong to an active source node')
            scope=payload.get('scope')
            if scope is not None and tasks.scopes.get(scope,{}).get('task_id')!=task_id:raise AgenticError('resources','Invalid resource scope')
            if scope is not None:
                capability=self.kernel.catalog.get(payload.get('capability'))
                params=capability.validate(payload.get('params',{}))
                required={c.name for c in capability.usage(params).resources if c.name.startswith(('robot.','mock.'))}
                if not required.issubset(self.kernel.scheduler.resources.scopes.get(scope,frozenset())):raise AgenticError('resource_scope','Phase must reserve every device needed by its SDK calls')
            return {'id':self.kernel.scheduler.submit(task_id,payload.get('capability'),payload.get('params',{}),
                after=payload.get('after',[]),timeout=payload.get('timeout'),source_node=node,app_call=payload.get('app_call'),scope=scope)}
        if method=='approve':
            if not admin:raise AgenticError('unauthorized','Only the client may approve motion')
            self.kernel.scheduler.approve(task_id,payload.get('id'),payload.get('allow'));return {'recorded':True}
        if method=='operation':return self.kernel.scheduler.get(task_id,payload.get('id'))
        if method=='operations':return [op.to_dict() for op in self.kernel.scheduler.operations.values() if op.task_id==task_id]
        raise AgenticError('method','Unknown RPC method')

    async def handle(self, reader, writer):
        try:
            raw = await bounded(reader.readline(), 10)
            if len(raw) > MAX_MESSAGE or not raw.endswith(b"\n"):
                raise AgenticError("request", "Invalid request size or framing")
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise AgenticError("request", "Request must be an object")
            result = await self.dispatch(payload)
            reply = {"ok": True, "result": result}
        except AgenticError as error:
            reply = {"ok": False, "error": error.to_dict()}
        except (ValueError, TypeError, asyncio.TimeoutError):
            reply = {"ok": False, "error": {"code": "request", "message": "Malformed request"}}
        except Exception:
            reply = {"ok": False, "error": {"code": "internal", "message": "Kernel request failed"}}
        try:
            data = encode(reply)
            if len(data) > MAX_MESSAGE:
                data = encode({"ok": False, "error": {"code": "response_size", "message": "Response too large"}})
            writer.write(data)
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()
