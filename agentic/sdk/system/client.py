"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""
from typing import Any
from agentic.sdk.invocation import Call,Method
from agentic.sdk.contracts import CONTRACTS
from .types import (
    InfoRequest,
    InfoResult,
    SleepRequest,
    SleepResult,
)

class SystemSDK:
    def __init__(self,channel):self._channel=channel

    def info(self)->Call[InfoResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['system.info'], InfoRequest, InfoResult),
            InfoRequest(),
        )

    def sleep(self, seconds:float)->Call[SleepResult]:
        return Call(
            self._channel,
            Method(CONTRACTS['system.sleep'], SleepRequest, SleepResult),
            SleepRequest(seconds=seconds),
        )
