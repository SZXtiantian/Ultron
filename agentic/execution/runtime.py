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


async def run_worker(config, endpoint, task, source):
    validate(source)
    clean = {name: value for name, value in os.environ.items()
             if name.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "LANG", "LC_ALL", "HOME", "USERPROFILE"}}
    clean["PYTHONDONTWRITEBYTECODE"] = "1"
    process = await asyncio.create_subprocess_exec(*python_command("agentic.execution.worker"),
               stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
               cwd=config.root, env=clean)
    task_endpoint = {**endpoint, "token": task["secret"]}
    payload = encode({"root": str(config.root), "endpoint": task_endpoint, "task": task, "script": source})
    try:
        output, stderr = await asyncio.wait_for(process.communicate(payload), config.task_timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        process.kill()
        await process.wait()
        raise AgenticError("task_timeout", "Task process exceeded its deadline or was cancelled") from None
    try:
        if process.returncode or len(output) > 512 * 1024:
            raise ValueError("worker failed")
        return json.loads(output)
    except (ValueError, UnicodeError):
        raise AgenticError("task_process", "Task process failed or returned invalid output") from None


async def task(config, *, request=None, script=None, plan_only=False, approve=None, progress=None):
    endpoint = await connect(config, start=True)
    admin = Transport(endpoint)
    identity = await admin.request("open_task")
    transport = Transport(endpoint, identity)
    sdk = SDK(transport)
    directory = config.root / "var/tasks" / identity["id"]
    directory.mkdir(mode=0o700)
    report = {"task_id": identity["id"], "mode": "plan" if plan_only else "execute"}
    seen = {}
    try:
        source = script if script is not None else await plan(sdk, request, Apps(config.root, sdk).catalog(), skills(config.root))
        validate(source)
        private_write(directory / "policy.py", source)
        if request is not None:
            private_write(directory / "request.txt", request)
        if plan_only:
            report.update(ok=True, script=source, executed=False)
        else:
            worker = asyncio.create_task(run_worker(config, endpoint, identity, source))
            try:
                while not worker.done():
                    operations = await transport.request("operations")
                    for operation in operations:
                        if progress and seen.get(operation['id']) != operation['state']:
                            seen[operation['id']] = operation['state']
                            await progress(operation)
                        if operation["state"] == "awaiting_approval":
                            decision = bool(await approve(operation)) if approve else False
                            await transport.request("approve", id=operation["id"], allow=decision)
                    await asyncio.wait({worker}, timeout=0.1)
                report.update(await worker, executed=True)
            finally:
                if not worker.done():
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)
    except AgenticError as error:
        report.update(ok=False, error=error.to_dict())
    finally:
        try:
            # Close first so failed workers cannot leave pending SDK operations running.
            closed = await transport.request("close_task")
            report["operations"] = closed["operations"]
            if progress:
                for operation in closed['operations']:
                    if seen.get(operation['id']) != operation['state']:
                        await progress(operation)
            if report.get("ok") and any(op["state"] != "succeeded" for op in closed["operations"]):
                report.update(ok=False, error={"code": "task_incomplete", "message": "Task left failed or unfinished SDK operations"})
        except AgenticError as error:
            report.update(ok=False, error=error.to_dict())
        private_write(directory / "result.json", json.dumps(report, ensure_ascii=False, indent=2))
    return report
