"""Capacity accounting and quarantine; ordering belongs to Admission."""
from agentic.kernel.admission import Admission
from agentic.kernel.requests import claims,capacities as validate_capacities

class Resources:
    def __init__(self, *, policy='fifo', capacities=None, aging_s=5, per_owner=8, queues=None):
        self.held, self.quarantined, self.scopes, self.owner_counts = {}, {}, {}, {}
        self.access = {}
        self.capacities = validate_capacities(capacities)
        self.per_owner, self.on_change = per_owner, None
        self.admission = Admission(self, queues=queues, policy=policy, aging_s=aging_s)

    @property
    def waiters(self): return self.admission.waiters
    def capacity(self, name): return self.capacities.get(name, 1)
    def feasible(self, ticket):
        return self.owner_counts.get(ticket['owner'],0)<self.per_owner and all(self.available(c) for c in ticket['claims'])
    def available(self, claim):
        current=self.access.get(claim.name,{})
        if claim.mode=='exclusive':return not current
        if claim.mode=='shared':return not current.get('exclusive') and not current.get('capacity') and current.get('shared',0)<64
        return not current.get('exclusive') and not current.get('shared') and current.get('capacity',0)+claim.units<=self.capacity(claim.name)
    def conflicts(self,a,b):
        return any(x.name==y.name and not x.mode==y.mode=='shared' for x in a['claims'] for y in b['claims'])
    def take(self, ticket):
        for claim in ticket['claims']:
            self.held[claim.name]=self.held.get(claim.name,0)+claim.units
            modes=self.access.setdefault(claim.name,{})
            modes[claim.mode]=modes.get(claim.mode,0)+claim.units
        owner = ticket['owner']; self.owner_counts[owner] = self.owner_counts.get(owner, 0) + 1
    def release(self, ticket):
        for claim in ticket['claims']:
            self.held[claim.name]-=claim.units
            if not self.held[claim.name]:del self.held[claim.name]
            modes=self.access[claim.name];modes[claim.mode]-=claim.units
            if not modes[claim.mode]:del modes[claim.mode]
            if not modes:del self.access[claim.name]
        owner = ticket['owner']; self.owner_counts[owner] -= 1
        if not self.owner_counts[owner]: del self.owner_counts[owner]
    def acquire(self, names, **kwargs): return self.admission.acquire(names, **kwargs)
    def snapshot(self):
        return {'policy': self.admission.policy, 'held': dict(self.held), 'capacities': dict(self.capacities),
                'access': {name:dict(modes) for name,modes in self.access.items()},
                'quarantined': dict(self.quarantined), 'queues': self.admission.snapshot(),
                'waiting': [{'owner': t['owner'], 'group': t['group'], 'resources': sorted(t['names']),
                             'queue': t['queue'], 'kind':t['kind'], 'id': t['id'],
                             'blocked_resources':[c.name for c in t['claims'] if not self.available(c)],
                             'request':t['request'].describe()} for t in self.waiters]}
    def quarantine(self, names, reason):
        for claim in claims(names): self.quarantined[claim.name] = reason
        if self.on_change: self.on_change()
