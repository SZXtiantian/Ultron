"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from dataclasses import dataclass,field
from typing import Any
from agentic.sdk.types import Request,Result

@dataclass(frozen=True,kw_only=True)
class InfoRequest(Request):
    pass

@dataclass(frozen=True,kw_only=True)
class InfoResult(Result):
    platform: str
    machine: str
    python: str

@dataclass(frozen=True,kw_only=True)
class SleepRequest(Request):
    seconds: float

@dataclass(frozen=True,kw_only=True)
class SleepResult(Result):
    requested_seconds: float
    elapsed_seconds: float
    clock: str

