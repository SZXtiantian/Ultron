"""Operations are bound by trusted domain services, never by generated policies."""
from dataclasses import dataclass, replace
from typing import Awaitable, Callable
from agentic.sdk.errors import AgenticError
from agentic.sdk.contracts import CONTRACTS
from agentic.kernel.requests import ResourceClaim,ResourceUsage,claims,KINDS


@dataclass(frozen=True)
class Capability:
    name: str
    description: str
    resources: tuple[ResourceClaim, ...]
    handler: Callable[..., Awaitable]
    validate: Callable[[dict], dict]
    motion: bool = False
    simulated: bool = False
    cancellation: str = "drain"
    approval_summary: Callable[[dict], dict] | None = None
    queue: str | None = None
    kind: str = 'internal'
    resource_resolver: Callable[[dict], ResourceUsage] | None = None
    uncertain_resources: tuple[str, ...] | None = None
    metadata: dict | None = None

    def __post_init__(self):
        object.__setattr__(self,'resources',claims(self.resources,default='exclusive'))
        if self.kind not in KINDS:raise ValueError('Invalid capability kind')

    @property
    def resource_names(self):return tuple(c.name for c in self.resources)

    def usage(self,params):
        result=self.resource_resolver(params) if self.resource_resolver else ResourceUsage(
            self.resources,self.resource_names if self.uncertain_resources is None and self.motion else self.uncertain_resources or ())
        if not isinstance(result,ResourceUsage):raise AgenticError('resource_policy','Invalid resolved resource usage')
        envelope={c.name:c for c in self.resources}
        for claim in result.resources:
            allowed=envelope.get(claim.name)
            if allowed is None or not (allowed.mode==claim.mode or allowed.mode=='exclusive' and claim.mode=='shared') or claim.units>allowed.units:
                raise AgenticError('resource_policy','Resolved resource usage exceeds published envelope')
        if self.uncertain_resources is not None and not set(result.uncertain)<=set(self.uncertain_resources):
            raise AgenticError('resource_policy','Resolved uncertainty exceeds published envelope')
        return result

    def describe(self):
        contract=CONTRACTS.get(self.name)
        return {"name": self.name, "description": self.description,
                "queue": self.queue, "kind":self.kind,"resources": self.resource_names,
                "resource_claims":[c.describe() for c in self.resources],
                "resource_resolution":"arguments" if self.resource_resolver else "fixed",
                "uncertain_resources":list(self.uncertain_resources if self.uncertain_resources is not None else self.resource_names if self.motion else ()),
                "motion": self.motion, "simulated": self.simulated, "cancellation": self.cancellation,
                **(self.metadata or {}),**(contract.describe() if contract else {})}

    def validate_result(self,value):
        from agentic.sdk.schema import json_copy
        contract=CONTRACTS.get(self.name)
        result=contract.output(value) if contract else json_copy(value)
        if contract and isinstance(result,dict) and 'simulated' in result and result['simulated']!=self.simulated:
            raise AgenticError('result_contract','Backend simulation flag disagrees with registered capability')
        return result


def builtin(name, resources, handler, *, simulated=False, approval_summary=None, resource_resolver=None, uncertain_resources=None,
            description=None):
    from agentic.kernel.bindings import PROFILES
    contract=CONTRACTS[name];profile=PROFILES[name]
    return Capability(name,contract.description if description is None else description,resources,handler,contract.inputs,
                      motion=contract.effect=='motion' and not simulated,simulated=simulated,approval_summary=approval_summary,queue=profile.queue,kind=profile.kind,
                      resource_resolver=resource_resolver,uncertain_resources=uncertain_resources,
                      cancellation='unknown_after_dispatch' if contract.effect=='motion' and not simulated else 'cooperative' if name in ('system.sleep','system.info') or simulated else 'drain')


class Catalog:
    def __init__(self):
        self.capabilities = {}

    def register(self, capability: Capability):
        if capability.name in self.capabilities:
            raise ValueError(f"Duplicate capability: {capability.name}")
        from agentic.kernel.queues import DOMAINS
        if capability.queue is not None and capability.queue not in DOMAINS: raise ValueError('Unknown capability queue')
        contract=CONTRACTS.get(capability.name)
        if contract:
            from agentic.kernel.bindings import PROFILES
            profile=PROFILES[capability.name]
            if capability.queue!=profile.queue or capability.kind!=profile.kind:raise ValueError('Built-in execution profile disagrees with binding')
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
