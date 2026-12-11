"""Kernel-owned worker process groups; never inherit provider secrets."""
from agentic.kernel.deadlines import bounded
import asyncio,json,os,signal,subprocess
from agentic.protocol.codec import encode
from agentic.sdk.errors import AgenticError


async def terminate(process):
    if process is None:return
    # Kill the owned group even if the group leader already exited.
    if os.name!='nt':
        try:os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError:pass
    elif process.returncode is None:
        killer=await asyncio.create_subprocess_exec('taskkill','/PID',str(process.pid),'/T','/F',stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
        await killer.wait()
    if process.returncode is None:
        try:await bounded(process.wait(),2)
        except asyncio.TimeoutError:process.kill();await process.wait()
    if os.name!='nt':
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass


async def spawn(*args,**kwargs):
    """Cancellation during OS spawn still waits for and reaps the owned child."""
    creation=asyncio.create_task(asyncio.create_subprocess_exec(*args,**kwargs))
    try:return await asyncio.shield(creation)
    except asyncio.CancelledError:
        try:process=await creation
        except Exception:raise asyncio.CancelledError from None
        await terminate(process)
        raise


async def run(config,endpoint,identity,source,on_start,configurations=None,*,app=None):
    from agentic.execution.runtime import python_command
    env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','LANG','LC_ALL','HOME','USERPROFILE'}}
    env['PYTHONDONTWRITEBYTECODE']='1'
    kwargs={'start_new_session':True} if os.name!='nt' else {'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW}
    managed=False
    if app is None:
        record=json.loads((config.root/'var/tasks'/identity['id']/'acb.json').read_text())
        managed=(config.root/'var/data/acb/managed'/record['conversation_id']/record['request_id']).is_file()
    payload=encode({'root':str(config.root),'endpoint':{**endpoint,'token':identity['secret']},
                    'task':identity,'script':source,'configurations':configurations,'managed':managed,'app':app})
    process=await spawn(*python_command('agentic.execution.worker'),cwd=config.root,env=env,
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,**kwargs)
    on_start(process)
    async def read_limited(stream):
        data=bytearray()
        while True:
            block=await stream.read(65536)
            if not block:return bytes(data)
            data.extend(block)
            if len(data)>512*1024:raise AgenticError('task_process','Worker output exceeded limit')
    async def communicate():
        process.stdin.write(payload);await process.stdin.drain();process.stdin.close()
        output,_=await asyncio.gather(read_limited(process.stdout),read_limited(process.stderr));await process.wait()
        if process.returncode:raise AgenticError('task_process','Worker exited unsuccessfully')
        try:return json.loads(output)
        except ValueError:raise AgenticError('task_process','Worker returned invalid output') from None
    try:return await communicate()
    finally:await terminate(process)
