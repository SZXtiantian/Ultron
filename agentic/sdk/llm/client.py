"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from typing import Any
from agentic.sdk.invocation import Call,Method
from agentic.sdk.contracts import CONTRACTS
from .types import (
    ChatRequest,
    ChatResult,
)

class LLMSDK:
    def __init__(self,channel):self._channel=channel

    def chat(self, messages:list[dict[str, str] | dict[str, Any]], *, timeout:float | None=None)->Call[ChatResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['llm.chat'], ChatRequest, ChatResult),
            ChatRequest(messages=messages),
            timeout=timeout,
        )
