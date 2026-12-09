"""Physical action admission and per-operation operator decisions."""
from agentic.kernel.deadlines import bounded
import asyncio
import time
from agentic.sdk.errors import AgenticError
class Permissions:
    def __init__(self,allow_motion=False,require_confirmation=True):
        self.allow_motion=allow_motion;self.require_confirmation=require_confirmation;self.pending={}
    def check(self,capability):
        if capability.motion and not self.allow_motion:
            raise AgenticError('motion_disabled','Physical motion is disabled')
    def prepare(self,capability,params):
        if not capability.motion:return None
        approval=capability.approval_summary(params) if capability.approval_summary else {'summary':capability.description,'parameters':params}
        if not self.require_confirmation:
            approval.update(decision='auto_approved',source='robot.require_motion_confirmation',decided_at=time.time())
        return approval
    def request(self,op):
        if op.approval is not None and self.require_confirmation:
            op.state='awaiting_approval';self.pending[op.id]=asyncio.get_running_loop().create_future()
    async def wait(self,op):
        if op.id in self.pending:
            if not await bounded(asyncio.shield(self.pending[op.id]),120):
                raise AgenticError('approval_denied','Operator declined this physical movement')
            op.state='queued'
    def approve(self,op,allow):
        future=self.pending.get(op.id)
        if not isinstance(allow,bool) or future is None or future.done() or op.state!='awaiting_approval':
            raise AgenticError('approval','Operation is not awaiting an operator decision')
        future.set_result(allow)
        op.approval.update(decision='approved' if allow else 'declined',decided_at=time.time())
    def forget(self,operation_id):
        future=self.pending.pop(operation_id,None)
        if future is not None and not future.done():future.cancel()
