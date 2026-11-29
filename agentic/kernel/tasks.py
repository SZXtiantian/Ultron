"""One active user task, deadline, cleanup and operation persistence."""
import asyncio
import json
import time
import uuid
from agentic.config import new_token,private_write
from agentic.sdk.errors import AgenticError
class Tasks:
    def __init__(self,config,scheduler):
        self.config=config;self.scheduler=scheduler;self.current=None;self.closing=False
    def open(self):
        if self.current or self.closing:raise AgenticError('busy','Another user task is active')
        self.current={'id':uuid.uuid4().hex,'secret':new_token(),'deadline':time.monotonic()+self.config.task_timeout}
        return {'id':self.current['id'],'secret':self.current['secret']}

    async def finish(self):
        if not self.current or self.closing:
            return
        self.closing = True
        try:
            task_id = self.current["id"]
            await self.scheduler.close_task(task_id)
            operations = [op.to_dict() for op in self.scheduler.operations.values() if op.task_id == task_id]
            directory = self.config.root / "var/tasks" / task_id
            directory.mkdir(mode=0o700, exist_ok=True)
            private_write(directory / "operations.json", json.dumps(operations, ensure_ascii=False, indent=2))
            self.scheduler.forget_task(task_id)
            self.current = None
            return operations
        finally:
            self.closing = False

    async def _watch(self):
        while True:
            await asyncio.sleep(0.2)
            if self.current and time.monotonic() >= self.current["deadline"]:
                await self.finish()

