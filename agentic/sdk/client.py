"""Public SDK composition. Domain calls are typed; transport is private."""
from agentic.sdk.invocation import Call,Operation,Channel,T
from agentic.sdk.robot.client import RobotSDK
from agentic.sdk.llm.client import LLMSDK
from agentic.sdk.system.client import SystemSDK
from agentic.sdk.memory.client import MemorySDK

class SDK:
    def __init__(self,transport):
        self._channel=Channel(transport)
        self.robot=RobotSDK(self._channel);self.llm=LLMSDK(self._channel);self.system=SystemSDK(self._channel);self.memory=MemorySDK(self._channel)
    async def submit(self,call:Call[T],*,after: list[Operation]|tuple=(),timeout:float|None=None)->Operation[T]:
        return await self._channel.submit(call,after=after,timeout=timeout)
    async def wait(self,operation:Operation[T])->T:return await self._channel.wait(operation)
    async def catalog(self)->list[dict]:return await self._channel._transport.request('catalog')
