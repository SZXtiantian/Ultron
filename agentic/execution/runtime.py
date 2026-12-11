"""Kernel lifecycle and isolated policy execution; all state stays under root."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from agentic.config import Config, private_write
from agentic.execution.apps import Apps, skills
from agentic.execution.planner import plan
from agentic.execution.policy import validate
from agentic.sdk.errors import AgenticError
from agentic.protocol.codec import encode
from agentic.sdk.client import SDK
from agentic.protocol.transport import Transport

PACKAGE_ROOT = str(Path(__file__).resolve().parents[2])


def python_command(module):
    # Explicit code location supports both source checkout and installed wheel, independent of cwd.
    return [sys.executable, "-c", "import sys,runpy;sys.path.insert(0," + repr(PACKAGE_ROOT)
            + ");runpy.run_module(" + repr(module) + ",run_name='__main__')"]


def endpoint_from(root):
    try:
        return json.loads((root / "var/run/kernel.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AgenticError("kernel_unavailable", "No kernel endpoint; start the kernel first") from None


async def connect(config, *, start=False):
    try:
        endpoint = endpoint_from(config.root)
        await Transport(endpoint).request("health")
        return endpoint
    except AgenticError:
        if not start:
            raise
    with (config.root / "var/log/kernel.log").open("ab") as log:
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        process = subprocess.Popen(python_command("agentic.kernel.server") + ["--root", str(config.root)],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=config.root, **kwargs)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            endpoint = endpoint_from(config.root)
            await Transport(endpoint).request("health")
            return endpoint
        except AgenticError:
            await asyncio.sleep(0.05)
        if process.poll() is not None:
            # Another racing client may own the root; only a healthy authenticated endpoint counts.
            break
    raise AgenticError("kernel_start", "Kernel failed to start; see var/log/kernel.log")


async def acb_client(config, conversation_id='cli'):
    from agentic.execution.acb.client import ACBClient
    return ACBClient(Transport(await connect(config,start=True)),conversation_id)


async def acb_create(config, goal, *, conversation_id='cli', **options):
    client = await acb_client(config, conversation_id)
    return await client.acb_create(goal, **options)


async def task(config, *, request=None, script=None, plan_only=False, approve=None, progress=None,
               conversation_id='cli',request_id=None,after=None,replace=None,on_submitted=None):
    endpoint=await connect(config,start=True);admin=Transport(endpoint)
    if script is None and not plan_only:
        from agentic.execution.acb.client import ACBClient
        client=ACBClient(admin,conversation_id)
        for predecessor in after or ():
            try:
                await client.acb_read(predecessor)
            except AgenticError as error:
                if error.code!='not_found':
                    raise
                previous=await follow(admin,predecessor)
            else:
                previous=await client.follow(predecessor,progress,approve)
            if not previous['ok']:
                raise AgenticError('dependency_failed','Preceding task did not succeed')
        options={k:v for k,v in dict(request_id=request_id,replace=replace).items() if v is not None}
        row=await client.acb_create(request,**options)
        if on_submitted:
            await on_submitted({**row,'id':row['acb_id']})
        return await client.follow(row['acb_id'],progress,approve)
    # Interactive clients plan before submission. Retain a scoped planning task for Python callers.
    if script is None:
        from agentic.execution.apps import skills
        from agentic.execution.planner import INSTRUCTIONS
        import json
        model=await admin.request('model_start',messages=[{'role':'system','content':INSTRUCTIONS+'\nCapabilities:'+json.dumps(await admin.request('catalog'))+
            '\nApps:'+json.dumps(Apps(config.root,None).catalog())+'\nSkills:'+json.dumps(skills(config.root))},{'role':'user','content':request}],conversation_id=conversation_id)
        try:
            while True:
                reply=await admin.request('model_status',model_id=model['id'])
                if reply['state'] not in ('queued','running'):
                    if reply['state']!='succeeded':raise AgenticError(**reply['error'])
                    response=reply['result'];break
                await asyncio.sleep(.05)
        finally:await admin.request('model_cancel',model_id=model['id'])
        script=response['content'].strip()
    identity=await admin.request('submit_task',source=script,request=request,plan_only=plan_only,
                                 conversation_id=conversation_id,request_id=request_id,after=after,replace=replace)
    if on_submitted:await on_submitted(identity)
    return await follow(admin,identity['id'],approve=approve,progress=progress)


async def follow(admin,key,*,approve=None,progress=None):
    seen={};asked=set();approvals={}
    async def decide(op):
        allow=bool(await approve(op)) if approve else False
        # Approval is scoped by the ACB's current credential, never a model argument.
        await admin.request('approve_operation',acb_id=key,id=op['id'],allow=allow)
    try:
        while True:
            snapshot=await admin.request('task_status',acb_id=key)
            operations=snapshot.get('operations',snapshot.get('report',{}).get('operations',[]))
            for operation in operations:
                marker=(operation['state'],operation.get('waiting_reason'))
                if progress and seen.get(operation['id'])!=marker:
                    seen[operation['id']]=marker;await progress(operation)
                if not snapshot['done'] and operation['state']=='awaiting_approval' and operation['id'] not in asked:
                    asked.add(operation['id']);approvals[operation['id']]=asyncio.create_task(decide(operation))
            if snapshot['done']:return snapshot['report']
            await asyncio.sleep(.1)
    finally:
        for pending in approvals.values():
            if not pending.done():pending.cancel()
        if approvals:await asyncio.gather(*approvals.values(),return_exceptions=True)
