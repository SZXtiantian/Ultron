"""Administrative Python client for the same parent lifecycle used by the TUI."""
import asyncio
from .contracts import DORMANT
from agentic.sdk.errors import AgenticError


class ACBClient:
    def __init__(self,transport,conversation_id='cli'):
        self.transport=transport
        self.conversation_id=conversation_id

    async def request(self,method,**params):
        return await self.transport.request(method,conversation_id=self.conversation_id,**params)

    async def acb_create(self,goal,**options):
        return await self.request('acb_create',goal=goal,**options)

    async def acb_read(self,acb_id):
        return await self.request('acb_read',acb_id=acb_id)

    async def acb_list(self):
        return await self.request('acb_list')

    async def acb_update(self,acb_id,revision,patch):
        return await self.request('acb_update',acb_id=acb_id,revision=revision,patch=patch)

    async def export_experience(self,acb_id):
        return await self.request('acb_export',acb_id=acb_id)

    async def search_experience(self,acb_id,query):
        return await self.request('acb_experience_search',acb_id=acb_id,query=query)

    async def propose_skill_candidate(self,acb_id):
        return await self.request('acb_candidate',acb_id=acb_id)

    async def acb_pause(self,acb_id):
        return await self.request('acb_pause',acb_id=acb_id)

    async def acb_resume(self,acb_id):
        return await self.request('acb_resume',acb_id=acb_id)

    async def acb_cancel(self,acb_id):
        return await self.request('acb_cancel',acb_id=acb_id)

    async def acb_events(self,acb_id,cursor=0,limit=100):
        return await self.request('acb_events',acb_id=acb_id,cursor=cursor,limit=limit)

    async def sub_acb_list(self,parent_acb_id):
        return await self.request('sub_acb_list',parent_acb_id=parent_acb_id)

    async def sub_acb_read(self,sub_acb_id):
        return await self.request('sub_acb_read',sub_acb_id=sub_acb_id)

    async def follow(self,key,progress=None,approve=None):
        from agentic.execution.runtime import follow
        followed=set()
        seen={}
        while True:
            # Poll state by ACB ID. A read retry cannot resubmit a model or device action.
            for attempt in range(3):
                try:
                    row=await self.request('acb_read',acb_id=key,summary=True)
                    break
                except AgenticError as exc:
                    if exc.code!='kernel_unavailable' or attempt==2:raise
                    await asyncio.sleep(.25*(attempt+1))
            if row.get('runtime_version')==2 and (progress or approve):
                for op in await self.request('acb_operations',acb_id=key):
                    state=(op['state'],op.get('waiting_reason'))
                    if seen.get(op['id'])==state:continue
                    seen[op['id']]=state
                    if progress:await progress(op)
                    if op['state']=='awaiting_approval':
                        await self.request('acb_approve',acb_id=key,operation_id=op['id'],allow=bool(approve and await approve(op)))
            current=row['current_execution_id']
            child=await self.request('sub_acb_read',sub_acb_id=current,summary=True) if current else {}
            for field in ('kernel_task_id','observation_task_id'):
                task_id=child.get(field)
                if task_id and task_id not in followed:
                    await follow(self.transport,task_id,progress=progress,approve=approve)
                    followed.add(task_id)
            if row['status'] in DORMANT:
                if child.get('kernel_task_id'):
                    final=await self.transport.request('task_status',acb_id=child['kernel_task_id'])
                    child['report']=final.get('report')
                return parent_report(row,child)
            await asyncio.sleep(.1)


def parent_report(row,child):
    if row.get('runtime_version')==2:
        return dict(acb_id=row['acb_id'],task_id=row['acb_id'],state=row['status'].lower(),
                    ok=row['status']=='SUCCEEDED',executed=bool(row['execution_state'] or row['evidence_refs']),
                    result=row.get('answer'),acceptance={'state':row['status'],'evidence':row['evidence_refs']},
                    verified_progress=row['verified_progress'],error=row.get('error'),policy_revision=row['policy_revision'])
    last=(child or {}).get('report') or {}
    observation=(child or {}).get('native_verification') or {}
    return {**last,'acb_id':row['acb_id'],'task_id':row['acb_id'],'state':row['status'].lower(),
            'ok':row['status']=='SUCCEEDED','executed':bool((child or {}).get('kernel_task_id') or row['current_policy_revision']>1),
            'result_source':'kernel_policy_return' if 'result' in last else None,
            'acceptance':{'state':row['status'],'criteria':row.get('acceptance_criteria',[]),
                          'assessments':observation.get('assessments',{}),'sensor_task':observation.get('sensor_task')},
            'verified_progress':row['verified_progress'],'error':row.get('error') or last.get('error'),
            'parent_acb':True,'policy_revision':row['current_policy_revision']}
