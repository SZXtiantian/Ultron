"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from dataclasses import dataclass,field
from typing import Any
from agentic.sdk.types import Request,Result

@dataclass(frozen=True,kw_only=True)
class RememberRequest(Request):
    key: str
    value: str
    scope: str = 'session'

@dataclass(frozen=True,kw_only=True)
class RememberResult(Result):
    key: str
    scope: str
    updated_at: float
    stored: bool

@dataclass(frozen=True,kw_only=True)
class SearchRequest(Request):
    query: str
    scope: str = 'session'
    limit: int = 5

@dataclass(frozen=True,kw_only=True)
class SearchResult(Result):
    scope: str
    entries: list[dict[str, Any]]

@dataclass(frozen=True,kw_only=True)
class ForgetRequest(Request):
    key: str
    scope: str = 'session'

@dataclass(frozen=True,kw_only=True)
class ForgetResult(Result):
    key: str
    scope: str
    deleted: bool
