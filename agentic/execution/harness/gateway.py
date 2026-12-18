"""Bounded local IPC from a single sandboxed parent to native Models."""
import asyncio
import json
import os
import stat
import time
from ...sdk.errors import AgenticError


class Gateway:
    def __init__(self, runtime, kernel, facts, full=False):
        self.runtime, self.kernel = runtime,kernel
        self.facts, self.full = facts,full
        self.requests = []
        self.root_error = None
        self.fds = []
        runtime.gateway = self

    def start(self):
        for name in ('requests','responses'):
            path = self.runtime.root/name
            if not path.exists():
                os.mkfifo(path,0o600)
            if not stat.S_ISFIFO(path.lstat().st_mode):
                raise ValueError('invalid IPC endpoint')
            self.fds.append(os.open(path,os.O_RDWR|os.O_NONBLOCK|os.O_NOFOLLOW))
        self.task = asyncio.create_task(self.serve())

    async def close(self):
        if hasattr(self,'task'):
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        for fd in self.fds:
            os.close(fd)
        self.fds.clear()

    async def ready(self, fd, write=False):
        loop=asyncio.get_running_loop()
        future=loop.create_future()
        register,remove = ((loop.add_writer,loop.remove_writer) if write else
                           (loop.add_reader,loop.remove_reader))
        def wake():
            if not future.done():
                future.set_result(None)
        register(fd,wake)
        try:
            await future
        finally:
            remove(fd)

    async def serve(self):
        rx,tx=self.fds
        buf=bytearray()
        while True:
            await self.ready(rx)
            buf.extend(os.read(rx,65536))
            if len(buf)>2**21:
                raise ValueError('gateway input overflow')
            if not buf.endswith(b'\n'):
                continue
            try:
                reply=await self.infer(json.loads(buf))
            except Exception as exc:
                code=getattr(exc,'code',type(exc).__name__)
                if not self.runtime.team:
                    self.root_error=code
                reply={'error':code}
            buf.clear()
            data=memoryview((json.dumps(reply)+'\n').encode())
            while data:
                await self.ready(tx,True)
                data=data[os.write(tx,data):]

    async def infer(self, request):
        rt=self.runtime
        row=rt.row()
        if row['runtime_instance_id']!=rt.instance:
            raise PermissionError('stale session')
        # Models.start checks unknown usage and reserves the remaining balance
        # atomically. In-flight calls (e.g. shadow verification) are already charged.
        purpose='compaction' if request.get('purpose')=='compaction' else 'planning'
        history=[m for m in request['messages'] if m.get('role') in ('user','assistant')
                 and m.get('source',{}).get('kind')!='runtime-context']
        role='root'
        agent=row['agent_id']
        if request['session']==rt.session:
            state=self.facts(row)
        else:
            binding=next((b for b in row.get('team',{}).values()
                          if b['session_id']==request['session']),None)
            if not binding or binding['state']!='busy' or binding['epoch']!=row['agent_epoch'] or (
                    binding['activation_id']!=request.get('activation') or binding['deadline']<=time.time()):
                raise PermissionError('invalid child')
            role=binding['role']
            agent=binding['agent_id']
            state={'scope':binding['scope'],'task':binding['task']}
            history=[]
        messages=[dict(role='system',content=json.dumps(dict(
            goal=row['original_goal'],role=role,authority='proposals only'))),
            dict(role='user',content=json.dumps(dict(
                purpose=purpose,history=history if self.full or purpose=='compaction' else history[-1:],
                state=state,revision=row['graph_revision'],progress=row['verified_progress'],
                budget=row['budget'],spent=row['spent']),ensure_ascii=False))]
        owner=self.kernel.acbs.agent.owner(row,'harness')
        owner.update(runtime_instance_id=rt.instance,harness_session=request['session'],
                     harness_agent=agent,harness_role=role)
        models=self.kernel.models
        root_plan=(role=='root' and purpose=='planning' and row.get('runtime_kind')=='harness')
        if root_plan:
            messages[0]['content']+=' Return only the requested JSON object.'
        key=models.start(messages,json_mode=root_plan,conversation_id=row['conversation_id'],purpose=purpose,owner=owner,
                         max_tokens=4096)['id']
        self.requests.append(key)
        try:
            await asyncio.wait_for(asyncio.shield(models.requests[key]['job']),
                                   min(60,row['deadline']-time.time()))
        except BaseException:
            models.cancel(key)
            raise
        rt.row()
        record=models.requests[key]
        if record.get('error'):
            raise AgenticError(record['error']['code'],'Native model call failed')
        result=record['result']
        if not result or not isinstance(result.get('usage',{}).get('total_tokens'),int):
            raise AgenticError('missing_model_usage','Missing model usage')
        finish=result.get('finish_reason')
        if finish=='length' or (root_plan and finish!='stop') or not (result.get('content') or '').strip():
            if not root_plan:
                raise RuntimeError('empty model output')
            reason={'length':'truncated','stop':'empty'}.get(finish,'unexpected_finish')
            with rt.store.edit(rt.key,lease=rt.lease) as (db,_):
                usage=result['usage']
                rt.store.event(db,rt.key,'harness.invalid_reply',dict(request=key,reason=reason,
                    finish_reason=finish,completion_tokens=usage.get('completion_tokens'),
                    reasoning_tokens=(usage.get('completion_tokens_details') or {}).get('reasoning_tokens')))
            # Do not inject fabricated assistant text into the SDK session.
            raise AgenticError('invalid_root_reply','Unusable structured model output')
        return {'content':result['content']}


def view(kernel, row, name, *, operation=None):
    """No generic invoke. Parent facts only, with epoch and ownership checked."""
    owner=kernel.acbs.agent.owner(row,'harness')
    kernel.acbs.check_owner(owner)
    current=kernel.acbs.store.read(row['acb_id'])
    if name=='task.read':
        return {k:current.get(k) for k in ('current_goal','goal_generation','graph_revision',
                'verified_progress','budget','spent','grasp_recovery')}
    if name=='operation.read':
        op=next((o for o in kernel.acbs.agent.history(row['acb_id']) if o['id']==operation),None)
        if not op or op['owner'].get('episode_id')!=owner['episode_id']:
            raise PermissionError('foreign operation')
        return {k:op.get(k) for k in ('id','capability','state','error','finished_at')}
    if name=='world.read' and kernel.world:
        state=dict(kernel.world.get_current_state())
        state['objects']=[dict(item) for item in state['objects']]
        if not state['episode_id'] or state['episode_id']!=current.get('harness_episode'):
            raise PermissionError('unbound episode')
        for item in state['objects']:
            for field in ('resource_handle','mask_ref','artifact_id'):
                item.pop(field,None)
        return state
    raise PermissionError('not a read view')
