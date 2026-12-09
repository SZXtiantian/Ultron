"""Trusted scheduling descriptors, independent of public SDK namespaces."""
from dataclasses import asdict, dataclass
import re
from agentic.sdk.errors import AgenticError

KINDS = frozenset({'query', 'compute', 'plan', 'command', 'artifact', 'write', 'model', 'timer', 'internal'})
SERIAL_RESOURCES = frozenset({'ros.servo_bus','ros.kinematics'})

def capacities(values=None):
    values={} if values is None else values
    if not isinstance(values,dict) or any(not isinstance(k,str) or type(v)is not int or not 1<=v<=64 for k,v in values.items()):
        raise AgenticError('config','Invalid resource capacities')
    if any((k.startswith(('robot.','mock.')) or k in SERIAL_RESOURCES) and v!=1 for k,v in values.items()):
        raise AgenticError('config','Device and serialized ROS channel capacity must remain one')
    return dict(values)

@dataclass(frozen=True)
class ResourceClaim:
    name: str
    mode: str = 'exclusive'
    units: int = 1

    def __post_init__(self):
        if not isinstance(self.name,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',self.name):
            raise AgenticError('resources','Invalid resource name')
        if self.mode not in {'shared','exclusive','capacity'} or type(self.units) is not int or not 1<=self.units<=64:
            raise AgenticError('resources','Invalid resource access or units')
        if self.mode!='capacity' and self.units!=1:raise AgenticError('resources','Only capacity claims accept multiple units')

    def describe(self):return asdict(self)

def claims(values, *, default='capacity'):
    result=tuple(v if isinstance(v,ResourceClaim) else ResourceClaim(v,default) for v in values)
    if len({c.name for c in result})!=len(result):raise AgenticError('resources','Duplicate resource claim')
    return result

@dataclass(frozen=True)
class ResourceUsage:
    resources: tuple[ResourceClaim, ...]
    uncertain: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self,'resources',claims(self.resources,default='exclusive'))
        object.__setattr__(self,'uncertain',tuple(self.uncertain))
        names={c.name for c in self.resources}
        if not set(self.uncertain)<=names:raise AgenticError('resource_policy','Uncertainty exceeds resource claims')

@dataclass(frozen=True)
class RequestOwner:
    session_id: str
    acb_id: str | None = None
    source: str = 'internal'

    def describe(self):return asdict(self)

@dataclass(frozen=True)
class Request:
    id: str
    owner: RequestOwner
    queue: str | None
    kind: str
    resources: tuple[ResourceClaim, ...]

    def describe(self):return asdict(self)
