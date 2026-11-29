"""Host information and scheduled monotonic waiting."""
import platform
import asyncio
import time
from agentic.kernel.catalog import builtin

class SystemService:
    async def info(self):
        return {"platform": platform.system(), "machine": platform.machine(), "python": platform.python_version()}
    async def sleep(self,seconds):
        started=time.perf_counter();deadline=started+seconds
        while (remaining:=deadline-time.perf_counter())>0:
            await asyncio.sleep(remaining)
        return {'requested_seconds':seconds,'elapsed_seconds':time.perf_counter()-started,'clock':'monotonic'}

    def register(self,registry):
        registry.register(builtin("system.info",(),self.info))
        registry.register(builtin("system.sleep",(),self.sleep))
