"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from typing import Any
from agentic.sdk.invocation import Call,Method
from agentic.sdk.contracts import CONTRACTS
from .types import (
    ForgetRequest,
    ForgetResult,
    RememberRequest,
    RememberResult,
    SearchRequest,
    SearchResult,
)

class MemorySDK:
    def __init__(self,channel):self._channel=channel

    def remember(self, key:str, value:str, scope:str='session')->Call[RememberResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['memory.remember'], RememberRequest, RememberResult),
            RememberRequest(key=key, value=value, scope=scope),
        )

    def search(self, query:str, scope:str='session', limit:int=5)->Call[SearchResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['memory.search'], SearchRequest, SearchResult),
            SearchRequest(query=query, scope=scope, limit=limit),
        )

    def forget(self, key:str, scope:str='session')->Call[ForgetResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['memory.forget'], ForgetRequest, ForgetResult),
            ForgetRequest(key=key, scope=scope),
        )
