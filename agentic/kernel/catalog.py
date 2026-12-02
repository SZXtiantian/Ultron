"""Operations are bound by trusted domain services, never by generated policies."""
from dataclasses import dataclass, replace
from typing import Awaitable, Callable
from agentic.sdk.errors import AgenticError
from agentic.sdk.contracts import CONTRACTS


@dataclass(frozen=True)
class Capability:
    name: str
    description: str
    resources: tuple[str, ...]
    handler: Callable[..., Awaitable]
    validate: Callable[[dict], dict]
    motion: bool = False
    simulated: bool = False
    cancellation: str = "drain"
    approval_summary: Callable[[dict], dict] | None = None

    def describe(self):
        contract=CONTRACTS.get(self.name)
        return {"name": self.name, "description": contract.description if contract else self.description,
                "resources": self.resources, "motion": self.motion, "simulated": self.simulated, "cancellation": self.cancellation,
                **(contract.describe() if contract else {})}

    def validate_result(self,value):
        from agentic.sdk.schema import json_copy
        contract=CONTRACTS.get(self.name)
        result=contract.output(value) if contract else json_copy(value)
        if contract and isinstance(result,dict) and 'simulated' in result and result['simulated']!=self.simulated:
            raise AgenticError('result_contract','Backend simulation flag disagrees with registered capability')
        return result


def builtin(name, resources, handler, *, simulated=False, approval_summary=None):
    contract=CONTRACTS[name]
    return Capability(name,contract.description,resources,handler,contract.inputs,
                      motion=contract.effect=='motion' and not simulated,simulated=simulated,approval_summary=approval_summary,
                      cancellation='unknown_after_dispatch' if contract.effect=='motion' and not simulated else 'cooperative' if name in ('system.sleep','system.info') or simulated else 'drain')


class Catalog:
    def __init__(self):
        self.capabilities = {}

    def register(self, capability: Capability):
        if capability.name in self.capabilities:
            raise ValueError(f"Duplicate capability: {capability.name}")
        contract=CONTRACTS.get(capability.name)
        if contract:
            if capability.motion != (contract.effect=='motion' and not capability.simulated):
                raise ValueError('Built-in capability motion flag disagrees with contract: '+capability.name)
            capability=replace(capability,validate=contract.inputs)
        self.capabilities[capability.name] = capability

    def get(self, name):
        if not isinstance(name,str):raise AgenticError('arguments','Capability name must be a string')
        try:
            return self.capabilities[name]
        except KeyError:
            raise AgenticError("unknown_capability", f"Capability unavailable: {name}") from None

    def describe(self):
        return [value.describe() for value in self.capabilities.values()]


def arguments(required=None, optional=None):
    required, optional = required or {}, optional or {}

    def validate(params):
        if not isinstance(params, dict) or set(params) - (required.keys() | optional.keys()):
            raise AgenticError("arguments", "Unknown argument or invalid argument object")
        if required.keys() - params.keys():
            raise AgenticError("arguments", f"Missing arguments: {sorted(required.keys() - params.keys())}")
        for name, value in params.items():
            rule = (required | optional)[name]
            if not rule(value):
                raise AgenticError("arguments", f"Invalid argument: {name}")
        return params
    return validate
