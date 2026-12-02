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
    def __init__(self, registry, *, allow_motion=False, require_motion_confirmation=True, timeout=30, audit=None, policy="fifo", capacities=None, cleanup_timeout=8):
        self.catalog, self.timeout = registry, timeout
        self.permissions = Permissions(allow_motion,require_motion_confirmation)
        self.resources = Resources(policy=policy,capacities=capacities)
        self.cleanup_timeout=cleanup_timeout;self.on_event=None;self.group_for=lambda key:key
        self.operations, self.jobs, self.events = {}, {}, {}
        self.log = EventLog(audit)

    def record(self,op):
        self.log.record(op)
        if self.on_event:self.on_event(op)

    def submit(self, task_id, name, params, *, after=(), timeout=None, source_node=None, app_call=None, scope=None):
        if sum(op.task_id==task_id for op in self.operations.values())>=512:
            raise AgenticError("operation_limit","Task operation limit exceeded")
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
        op.source_node=source_node;op.app_call=app_call
        op.approval = self.permissions.prepare(capability,params)
        self.operations[op.id] = op
        self.events[op.id] = asyncio.Event()
        self.permissions.request(op)
        self.record(op)
        self.jobs[op.id] = asyncio.create_task(self._run(op, capability, params, duration,scope))
        return op.id

    async def _run(self, op, capability, params, timeout,scope=None):
        async def execute():
            for dependency in op.dependencies:
                await self.events[dependency].wait()
                if self.operations[dependency].state != "succeeded":
                    op.state = "blocked"
                    op.error = {"code": "dependency_failed", "message": "Predecessor did not succeed"}
                    return
            op.waiting_reason="resources";self.record(op)
            async with self.resources.acquire(capability.resources,owner=op.task_id,group=self.group_for(op.task_id),scope=scope):
                op.waiting_reason=None
                op.state, op.started_at = "running", time.time()
                self.record(op)
                result = await capability.handler(**params)
                op.result, op.state = capability.validate_result(result), "succeeded"
        try:
            op.waiting_reason="approval" if op.state=="awaiting_approval" else "dependencies"
            await self.permissions.wait(op)
            await asyncio.wait_for(execute(), timeout)
        except asyncio.TimeoutError:
            op.state, op.error = "timed_out", {"code": "timeout", "message": "Operation deadline exceeded"}
            if capability.motion and op.started_at is not None:op.error['details']={'stage':'scheduler_timeout','command_may_have_been_sent':True}
        except asyncio.CancelledError:
            op.state, op.error = "cancelled", {"code": "cancelled", "message": "Task ended"}
            if capability.motion and op.started_at is not None:op.error['details']={'stage':'scheduler_cancelled','command_may_have_been_sent':True}
        except AgenticError as error:
            op.state, op.error = "failed", error.to_dict()
        except Exception:
            op.state, op.error = "failed", {"code": "backend_error", "message": "Backend failed; check provider configuration"}
        finally:
            if capability.motion and op.started_at is not None and op.error and 'details' not in op.error:
                op.error['details']={'command_may_have_been_sent':True,'stage':'backend_failure_unknown'}
            if capability.motion and op.error and op.error.get('details',{}).get('command_may_have_been_sent'):
                self.resources.quarantine(capability.resources,'Physical completion uncertain: '+op.id)
            op.waiting_reason=None
            op.finished_at = time.time()
            self.events[op.id].set()
            self.record(op)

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
        pending=set()
        if jobs:
            _,pending=await asyncio.wait(jobs,timeout=self.cleanup_timeout)
        for op in self.operations.values():
            if op.task_id!=task_id:continue
            if self.jobs[op.id] in pending:
                self.resources.quarantine(self.catalog.get(op.capability).resources,'Backend has not acknowledged cancellation: '+op.id)
            elif op.state not in TERMINAL:
                op.state,op.finished_at='cancelled',time.time()
                op.error={'code':'cancelled','message':'Task ended before dispatch'}
                self.events[op.id].set();self.record(op)
        return not pending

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
