"""Separate task process: receives no provider key or full kernel admin credential."""
import asyncio
import json
import sys
from agentic.execution.apps import Apps
from agentic.execution.policy import execute
from agentic.sdk.errors import AgenticError
from agentic.protocol.codec import encode
from agentic.sdk.client import SDK
from agentic.protocol.transport import Transport


async def run(payload):
    sdk = SDK(Transport(payload["endpoint"], payload["task"]))
    return await execute(payload["script"], sdk, Apps(payload["root"], sdk))


def main():
    # Linux resource cap is defense in depth, not a complete hostile-code sandbox.
    if sys.platform == "linux":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    try:
        payload = json.loads(sys.stdin.buffer.read(256 * 1024))
        result = {"ok": True, "result": asyncio.run(run(payload))}
        output = encode(result)
        if len(output) > 512 * 1024:
            raise AgenticError("result_size", "Task result is too large")
    except AgenticError as error:
        output = encode({"ok": False, "error": error.to_dict()})
    except Exception:
        output = encode({"ok": False, "error": {"code": "policy_execution", "message": "Task script failed"}})
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
