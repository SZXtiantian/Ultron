"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from dataclasses import dataclass,field
from typing import Any
from agentic.sdk.types import Request,Result

@dataclass(frozen=True,kw_only=True)
class ChatRequest(Request):
    messages: list[dict[str, str] | dict[str, Any]]

@dataclass(frozen=True,kw_only=True)
class ChatResult(Result):
    content: str
    model: str
    usage: dict[str, Any]
    finish_reason: str | None
