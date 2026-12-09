"""Scheduled LLM service; provider credentials remain in the adapter."""
from agentic.kernel.catalog import builtin
from agentic.kernel.requests import ResourceClaim
class LLMService:
    def __init__(self,provider):self.provider=provider
    async def chat(self,messages):return await self.provider.chat(messages)
    def register(self,registry):registry.register(builtin('llm.chat',(ResourceClaim('llm','capacity'),),self.chat))
