"""Logical request lanes. Classification is independent of hardware locks."""
from dataclasses import dataclass,field,replace
from agentic.sdk.errors import AgenticError

DOMAINS = ('model', 'memory', 'disembodied', 'storage', 'perception', 'manipulation', 'navigation')
LIMITS = dict(zip(DOMAINS, (2, 4, 4, 4, 2, 4, 1)))

@dataclass(frozen=True)
class QueueConfig:
    max_inflight: int
    max_pending: int = 128
    per_session_pending: int = 32
    policy: str = 'fifo'
    per_session_inflight: int = 4
    kind_limits: dict = field(default_factory=dict)

def configuration(overrides=None, policy='fifo'):
    overrides = {} if overrides is None else overrides
    if not isinstance(overrides, dict) or set(overrides) - set(DOMAINS):
        raise AgenticError('config', 'Unknown scheduling queue')
    result = {}
    for name in DOMAINS:
        values = overrides.get(name, {})
        if not isinstance(values, dict) or set(values) - {'max_inflight', 'max_pending', 'per_session_pending', 'policy', 'per_session_inflight', 'kind_limits'}:
            raise AgenticError('config', 'Invalid queue configuration: ' + name)
        defaults={'command':1} if name in ('manipulation','navigation') else {}
        config = QueueConfig(**{'max_inflight': LIMITS[name], 'policy': policy, 'kind_limits':defaults, **values})
        if config.policy not in ('fifo', 'fair') or any(type(v) is not int or not 1 <= v <= 4096
                for v in (config.max_inflight, config.max_pending, config.per_session_pending, config.per_session_inflight)):
            raise AgenticError('config', 'Invalid queue limits or policy: ' + name)
        from agentic.kernel.requests import KINDS
        if not isinstance(config.kind_limits,dict) or set(config.kind_limits)-KINDS or any(type(v)is not int or not 1<=v<=4096 for v in config.kind_limits.values()):
            raise AgenticError('config','Invalid queue kind limits: '+name)
        config=replace(config,kind_limits={**defaults,**config.kind_limits})
        result[name] = config
    return result

def domain_for(name):
    from agentic.kernel.bindings import PROFILES
    if name not in PROFILES:raise AgenticError('unknown_capability','No explicit execution profile: '+name)
    return PROFILES[name].queue
