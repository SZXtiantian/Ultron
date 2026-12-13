"""Single SDK-call scheduling, atomic resource admission and dependency outcomes."""
from agentic.kernel.deadlines import bounded
from agentic.kernel.identity import identity, verifying_evidence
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
    def __init__(self, registry, *, allow_motion=False, require_motion_confirmation=True, timeout=30, audit=None, policy="fifo", capacities=None, cleanup_timeout=8, queues=None, queue_timeout=300):
        self.catalog, self.timeout = registry, timeout
        self.permissions = Permissions(allow_motion,require_motion_confirmation)
        self.resources = Resources(policy=policy,capacities=capacities,queues=queues)
        self.admission=self.resources.admission;self.queue_timeout=queue_timeout
        self.effect_state = None
        self.on_submit = None
        self.model_submit = None
        self.check_owner = lambda owner: None
        self.cleanup_timeout=cleanup_timeout;self.on_event=None;self.group_for=lambda key:key
        self.operations, self.jobs, self.events = {}, {}, {}
        self.log = EventLog(audit)

    def record(self,op):
        self.log.record(op)
        if self.on_event:self.on_event(op)

    def submit(self, task_id, name, params, *, after=(), timeout=None, source_node=None, app_call=None, scope=None, owner=None, transport=None):
        if name=='llm.chat' and transport is None and self.model_submit:
            bound=owner or {'session_id':self.group_for(task_id),'acb_id':task_id,'source':'sdk'}
            return self.model_submit(params,bound,dict(after=after,timeout=timeout,source_node=source_node,
                                      app_call=app_call,scope=scope))
        if sum(op.task_id==task_id for op in self.operations.values())>=512:
            raise AgenticError("operation_limit","Task operation limit exceeded")
        if owner:
            self.check_owner(owner)
        capability = self.catalog.get(name)
        from agentic.sdk.schema import json_copy
        params = json_copy(capability.validate(params),code='arguments')
        self.permissions.check(capability)
        from agentic.sdk.contracts import CONTRACTS
        contract=CONTRACTS.get(name)
        verifying = name == 'evidence.verify' or (verifying_evidence() and
                    (capability.kind == 'model' or (capability.queue == 'perception' and capability.kind == 'query')))
        duration = timeout
        if duration is None and not verifying:
            metadata=capability.metadata or {}
            manifest=metadata.get('manifest',{}) if name.startswith('app.') else {}
            default=manifest.get('execution',{}).get('budget',{}).get('max_duration_s',self.timeout)
            duration=contract.timeout(params) if contract else metadata.get('timeout_s',default)
        if duration is not None and (isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= 86400):
            raise AgenticError("arguments", "Invalid operation timeout")
        if not isinstance(after, (tuple, list)) or any(not isinstance(x, str) for x in after):
            raise AgenticError("arguments", "Dependencies must be operation IDs")
        for predecessor in after:
            if predecessor not in self.operations or self.operations[predecessor].task_id != task_id:
                raise AgenticError("dependency", "Dependency is missing or belongs to another task")
        usage=capability.usage(params)
        op = Operation(uuid.uuid4().hex, task_id, name, list(after))
        op.scope_id=scope
        op.source_node=source_node;op.app_call=app_call;op.queue=capability.queue;op.kind=capability.kind
        op.owner={"session_id":self.group_for(task_id),"acb_id":task_id,"source":"sdk"}
        if owner:
            op.owner = dict(owner)
        op.resource_claims=[c.describe() for c in usage.resources]
        op.uncertain_resources=list(usage.uncertain)
        if capability.kind=='command' and not op.uncertain_resources:
            op.uncertain_resources=[c.name for c in usage.resources if c.name.startswith(('robot.','mock.'))]
        op.approval = self.permissions.prepare(capability,params)
        if self.on_submit:self.on_submit(op,params)
        self.operations[op.id] = op
        self.events[op.id] = asyncio.Event()
        self.permissions.request(op)
        self.record(op)
        self.jobs[op.id] = asyncio.create_task(self._run(op, capability, params, duration,scope,usage,transport,verifying))
        return op.id

    async def _run(self, op, capability, params, timeout,scope,usage,transport,verifying):
        async def execute():
            for dependency in op.dependencies:
                await self.events[dependency].wait()
                if self.operations[dependency].state != "succeeded":
                    op.state = "blocked"
                    op.error = {"code": "dependency_failed", "message": "Predecessor did not succeed"}
                    return
            op.ready_at=time.time()
            def waiting(reason):
                if op.waiting_reason!=reason:op.waiting_reason=reason;self.record(op)
            waiting('queue')
            async with self.admission.acquire(usage.resources,owner=op.task_id,group=op.owner["session_id"],
                scope=scope,queue=op.queue,key=op.id,on_wait=waiting,kind=op.kind,acb_id=op.owner.get('acb_id'),source=op.owner['source'],wait_timeout=None if verifying else self.queue_timeout):
                try:
                    if self.effect_state and capability.kind=='command' and hasattr(self.effect_state,'wait_for_retention'):
                        remaining=await self.effect_state.wait_for_retention(op,capability,timeout)
                    else:remaining=timeout
                    self.check_owner({**op.owner,"dispatch_id":op.id})
                    if self.effect_state:self.effect_state.before(op,capability,params)
                    op.waiting_reason=None
                    op.state, op.started_at = "running", time.time()
                    op.queue_wait_s=op.started_at-op.ready_at
                    self.record(op)
                    token=identity.set({'session':op.owner['session_id'],'source':op.task_id,'operation_id':op.id,'verifying_evidence':verifying})
                    try:result = await bounded((transport or capability.handler)(**params),remaining)
                    finally:identity.reset(token)
                    op.result=capability.validate_result(result)
                    if self.effect_state:self.effect_state.after(op,capability,params,op.result)
                    op.state="succeeded"
                except BaseException as error:
                    # Quarantine before releasing a lease, so another lane cannot dispatch
                    # between a failed physical command and its uncertainty being recorded.
                    if (capability.motion or capability.kind=='command') and op.started_at is not None:
                        details=error.details if isinstance(error,AgenticError) else None
                        if not details or details.get('command_may_have_been_sent',True):
                            self.resources.quarantine(op.uncertain_resources,'Physical completion uncertain: '+op.id)
                    raise
        try:
            op.waiting_reason="approval" if op.state=="awaiting_approval" else "dependencies"
            await self.permissions.wait(op)
            await execute()
        except asyncio.TimeoutError:
            op.state, op.error = "timed_out", {"code": "timeout", "message": "Operation deadline exceeded"}
            if (capability.motion or capability.kind=='command') and op.started_at is not None:op.error['details']={'stage':'scheduler_timeout','command_may_have_been_sent':True}
        except asyncio.CancelledError:
            op.state, op.error = "cancelled", {"code": "cancelled", "message": "Task ended"}
            if (capability.motion or capability.kind=='command') and op.started_at is not None:op.error['details']={'stage':'scheduler_cancelled','command_may_have_been_sent':True}
        except AgenticError as error:
            op.state, op.error = "failed", error.to_dict()
        except Exception:
            op.state, op.error = "failed", {"code": "backend_error", "message": "Backend failed; check provider configuration"}
        finally:
            if (capability.motion or capability.kind=='command') and op.started_at is not None and op.error and 'details' not in op.error:
                op.error['details']={'command_may_have_been_sent':True,'stage':'backend_failure_unknown'}
            if (capability.motion or capability.kind=='command') and op.error and op.error.get('details',{}).get('command_may_have_been_sent'):
                self.resources.quarantine(op.uncertain_resources,'Physical completion uncertain: '+op.id)
            op.waiting_reason=None
            op.finished_at = time.time()
            if op.started_at is not None:op.running_s=op.finished_at-op.started_at
            if op.cancel_requested_at is not None:op.cancellation_s=op.finished_at-op.cancel_requested_at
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

    def cancel_pending(self,key):
        op=self.operations.get(key)
        if op is None or op.started_at is not None or op.state in TERMINAL:
            return False
        job=self.jobs[key]
        op.cancel_requested_at=time.time()
        job.cancel()
        def finish(_):
            if op.finished_at is None:
                op.state='cancelled'
                op.error={'code':'cancelled','message':'Revoked before dispatch'}
                op.finished_at=time.time()
                self.events[key].set()
                self.record(op)
        job.add_done_callback(finish)
        return True

    async def close_task(self, task_id):
        operations=[op for op in self.operations.values() if op.task_id==task_id]
        jobs = [self.jobs[op.id] for op in operations]
        for operation,job in zip(operations,jobs):
            if not job.done():
                if operation.cancel_requested_at is None:operation.cancel_requested_at=time.time()
                job.cancel()
        pending=set()
        if jobs:
            _,pending=await asyncio.wait(jobs,timeout=self.cleanup_timeout)
        for op in operations:
            if self.jobs[op.id] in pending:
                self.resources.quarantine([c['name'] for c in op.resource_claims],'Backend has not acknowledged cancellation: '+op.id)
            elif op.state not in TERMINAL:
                op.state,op.finished_at='cancelled',time.time()
                if op.cancel_requested_at is not None:op.cancellation_s=op.finished_at-op.cancel_requested_at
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
