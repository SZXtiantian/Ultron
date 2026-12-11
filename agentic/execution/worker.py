"""Separate task process: receives no provider key or full kernel admin credential."""
import asyncio
import json
import sys
from agentic.execution.apps import Apps
from agentic.execution.compiler import execute
from agentic.sdk.errors import AgenticError
from agentic.protocol.codec import encode
from agentic.sdk.client import SDK
from agentic.protocol.transport import Transport


async def run(payload):
    sdk = SDK(Transport(payload["endpoint"], payload["task"]))
    from agentic.execution.app_contract import AppHandoff
    apps = Apps(payload["root"], sdk, configurations=payload.get("configurations"))
    apps.managed = payload.get("managed", False)
    trace={} if apps.managed else None
    try:
        if payload.get("app"):
            app=payload["app"]
            value=await apps.run(app["id"],**app["params"])
        else:
            value = await execute(payload["script"], sdk, apps,trace)
    except AppHandoff:
        value = apps.receipts[-1]['result']
    except AgenticError as exc:
        return {"ok":False,"error":exc.to_dict(),"receipts":apps.receipts,"dag_trace":trace}
    return {"ok": True, "result": value, "receipts": apps.receipts,"dag_trace":trace}


def main():
    # Linux resource cap is defense in depth, not a complete hostile-code sandbox.
    if sys.platform == "linux":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    try:
        payload = json.loads(sys.stdin.buffer.read(256 * 1024))
        result = asyncio.run(run(payload))
        output = encode(result)
        if len(output) > 512 * 1024:
            raise AgenticError("result_size", "Task result is too large")
    except AgenticError as error:
        output = encode({"ok": False, "error": error.to_dict()})
    except Exception as error:
        import traceback
        frames=traceback.extract_tb(error.__traceback__)
        line=next((frame.lineno for frame in reversed(frames) if frame.filename=='<task-policy>'),None)
        output=encode({'ok':False,'error':{'code':'policy_execution',
            'message':'Task script failed'+(' at line '+str(line) if line else '')+' ('+type(error).__name__+')',
            'details':{'stage':'policy_execution','exception_type':type(error).__name__,'source_line':line}}})
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
