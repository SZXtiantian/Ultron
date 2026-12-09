"""Kernel lifecycle; networking, tasks and scheduling have separate owners."""
import asyncio
import os
from agentic.config import new_token
from agentic.protocol.codec import MAX_MESSAGE
from agentic.kernel.bootstrap import Components
from agentic.kernel.scheduler import Scheduler
from agentic.kernel.tasks import Tasks
from agentic.kernel.gateway import Gateway
class Kernel:
    def __init__(self,config):
        self.config=config
        components=Components(config);self.catalog=components.catalog;self.robot=components.robot;self.memory=components.memory
        self.scheduler=Scheduler(self.catalog,allow_motion=config.robot.get('allow_motion',False),
            require_motion_confirmation=config.robot.get('require_motion_confirmation',True),
            timeout=config.call_timeout,audit=config.root/'var/log/operations.jsonl',
            policy=config.kernel.get('scheduling','fifo'),capacities=config.kernel.get('resources',{}),
            cleanup_timeout=config.kernel.get('cleanup_timeout',8),queues=config.kernel.get('queues'),
            queue_timeout=config.kernel.get('queue_timeout',300))
        import json
        from agentic.config import private_write
        fault_path=config.root/'var/data/resource_faults.json'
        if fault_path.exists():self.scheduler.resources.quarantined.update(json.loads(fault_path.read_text()))
        self.scheduler.resources.on_change=lambda:private_write(fault_path,json.dumps(self.scheduler.resources.quarantined))
        self.tasks=Tasks(config,self.scheduler);
        from agentic.kernel.models import Models
        self.models=Models(self);self.gateway=Gateway(self)
        self.token=new_token();self.server=None;self.watchdog=None;self.stop_requested=asyncio.Event()

    async def start(self):
        self.server = await asyncio.start_server(self.gateway.handle, "127.0.0.1", self.config.port, limit=MAX_MESSAGE)
        self.port = self.server.sockets[0].getsockname()[1]
        self.tasks.endpoint={"host":"127.0.0.1","port":self.port,"token":self.token}
        return {"host": "127.0.0.1", "port": self.port, "token": self.token, "pid": os.getpid()}

    async def stop(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        if self.watchdog:
            self.watchdog.cancel()
            await asyncio.gather(self.watchdog, return_exceptions=True)
        await self.models.stop()
        await self.tasks.shutdown()
        await self.scheduler.shutdown()
