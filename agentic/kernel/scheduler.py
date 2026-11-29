"""Single SDK-call scheduling, atomic resource admission and dependency outcomes."""
import asyncio
import math
import time
import uuid
from agentic.sdk.errors import AgenticError
from agentic.kernel.operations import Operation, TERMINAL
from agentic.kernel.resources import Resources
from agentic.kernel.permissions import Permissions
from agentic.kernel.events import EventLog




class Scheduler:
    def __init__(self, registry, *, allow_motion=False, require_motion_confirmation=True, timeout=30, audit=None):
        self.catalog, self.timeout = registry, timeout
        self.permissions = Permissions(allow_motion,require_motion_confirmation)
        self.resources = Resources()
        self.operations, self.jobs, self.events = {}, {}, {}
        self.log = EventLog(audit)

    def submit(self, task_id, name, params, *, after=(), timeout=None):
        capability = self.catalog.get(name)
        from agentic.sdk.schema import json_copy
        params = json_copy(capability.validate(params),code='arguments')
        self.permissions.check(capability)
        from agentic.sdk.contracts import CONTRACTS
        contract=CONTRACTS.get(name)
        duration = (contract.timeout(params) if contract else self.timeout) if timeout is None else timeout
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= 86400:
            raise AgenticError("arguments", "Invalid operation timeout")
        if not isinstance(after, (tuple, list)) or any(not isinstance(x, str) for x in after):
            raise AgenticError("arguments", "Dependencies must be operation IDs")
        for predecessor in after:
            if predecessor not in self.operations or self.operations[predecessor].task_id != task_id:
                raise AgenticError("dependency", "Dependency is missing or belongs to another task")
        op = Operation(uuid.uuid4().hex, task_id, name, list(after))
        op.approval = self.permissions.prepare(capability,params)
        self.operations[op.id] = op
        self.events[op.id] = asyncio.Event()
        self.permissions.request(op)
        self.log.record(op)
        self.jobs[op.id] = asyncio.create_task(self._run(op, capability, params, duration))
        return op.id

    async def _run(self, op, capability, params, timeout):
        async def execute():
            for dependency in op.dependencies:
                await self.events[dependency].wait()
                if self.operations[dependency].state != "succeeded":
                    op.state = "blocked"
                    op.error = {"code": "dependency_failed", "message": "Predecessor did not succeed"}
                    return
            async with self.resources.acquire(capability.resources):
                op.state, op.started_at = "running", time.time()
                self.log.record(op)
                result = await capability.handler(**params)
                op.result, op.state = capability.validate_result(result), "succeeded"
        try:
            await self.permissions.wait(op)
            await asyncio.wait_for(execute(), timeout)
        except asyncio.TimeoutError:
            op.state, op.error = "timed_out", {"code": "timeout", "message": "Operation deadline exceeded"}
            if capability.motion:op.error['details']={'stage':'scheduler_timeout','command_may_have_been_sent':True}
        except asyncio.CancelledError:
            op.state, op.error = "cancelled", {"code": "cancelled", "message": "Task ended"}
            if capability.motion:op.error['details']={'stage':'scheduler_cancelled','command_may_have_been_sent':True}
        except AgenticError as error:
            op.state, op.error = "failed", error.to_dict()
        except Exception:
            op.state, op.error = "failed", {"code": "backend_error", "message": "Backend failed; check provider configuration"}
        finally:
            op.finished_at = time.time()
            self.events[op.id].set()
            self.log.record(op)

    def approve(self, task_id, operation_id, allow):
        self.get(task_id, operation_id)
        self.permissions.approve(self.operations[operation_id],allow)

    def get(self, task_id, operation_id):
        op = self.operations.get(operation_id)
        if op is None or op.task_id != task_id:
            raise AgenticError("not_found", "Operation does not belong to this task")
        return op.to_dict()

    async def close_task(self, task_id):
        jobs = [self.jobs[op.id] for op in self.operations.values() if op.task_id == task_id]
        for job in jobs:
            if not job.done():
                job.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        # A coroutine cancelled before its first instruction still needs a terminal state.
        for op in self.operations.values():
            if op.task_id == task_id and op.state not in TERMINAL:
                op.state, op.finished_at = "cancelled", time.time()
                op.error = {"code": "cancelled", "message": "Task ended before dispatch"}
                self.events[op.id].set()
                self.log.record(op)

    async def shutdown(self):
        for task_id in {op.task_id for op in self.operations.values()}:
            await self.close_task(task_id)

    def forget_task(self, task_id):
        for operation_id in [op.id for op in self.operations.values() if op.task_id == task_id]:
            if not self.jobs[operation_id].done():
                raise RuntimeError("Cannot forget a running operation")
            self.jobs.pop(operation_id)
            self.events.pop(operation_id)
            self.operations.pop(operation_id)
            self.permissions.forget(operation_id)
