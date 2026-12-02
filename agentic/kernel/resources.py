"""Atomic capacity leases, conflict FIFO/fair rotation, and persistent quarantine."""
import asyncio
from contextlib import asynccontextmanager
from agentic.sdk.errors import AgenticError


class Resources:
    def __init__(self,*,policy='fifo',capacities=None,aging_s=5,per_owner=8):
        self.condition=asyncio.Condition();self.waiters=[];self.held={};self.quarantined={}
        self.policy=policy;self.capacities=capacities or {};self.aging_s=aging_s;self.per_owner=per_owner
        self.scopes={};self.last_group=None;self.owner_counts={};self.on_change=None
    def capacity(self,name):return self.capacities.get(name,1)
    def snapshot(self):
        return {'policy':self.policy,'held':dict(self.held),'capacities':dict(self.capacities),
                'quarantined':dict(self.quarantined),'waiting':[{'owner':t['owner'],'group':t['group'],'resources':sorted(t['names'])} for t in self.waiters]}
    def quarantine(self,names,reason):
        for name in names:self.quarantined[name]=reason
        if self.on_change:self.on_change()
    def feasible(self,ticket):
        return (self.owner_counts.get(ticket['owner'],0)<self.per_owner and
                all(self.held.get(n,0)<self.capacity(n) for n in ticket['names']))
    def winner(self):
        now=asyncio.get_running_loop().time()
        candidates=[]
        for i,t in enumerate(self.waiters):
            # A conflicting earlier request keeps its place, except fair rotation below.
            if self.feasible(t):candidates.append(t)
        if not candidates:return None
        if self.policy=='fifo':
            for t in candidates:
                earlier=self.waiters[:self.waiters.index(t)]
                if not any(t['names']&p['names'] for p in earlier):return t
            return None
        aged=[t for t in candidates if now-t['time']>=self.aging_s]
        return aged[0] if aged else next((t for t in candidates if t['group']!=self.last_group),candidates[0])
    @asynccontextmanager
    async def acquire(self,names,*,owner='',group='',scope=None):
        names=frozenset(names)-self.scopes.get(scope,frozenset());ticket={'names':names,'owner':owner,'group':group,'time':asyncio.get_running_loop().time()}
        acquired=False
        async with self.condition:
            self.waiters.append(ticket)
            try:
                def ready():
                    bad=names.intersection(self.quarantined)
                    if bad:raise AgenticError('resource_quarantined','Resource requires operator verification',{'resources':sorted(bad)})
                    return self.winner() is ticket
                while not ready():
                    try:await asyncio.wait_for(self.condition.wait(),min(self.aging_s,.25))
                    except asyncio.TimeoutError:pass
                for name in names:self.held[name]=self.held.get(name,0)+1
                self.owner_counts[owner]=self.owner_counts.get(owner,0)+1
                self.last_group=group;acquired=True
            finally:
                self.waiters.remove(ticket);self.condition.notify_all()
        try:yield
        finally:
            if acquired:
                async with self.condition:
                    for name in names:
                        self.held[name]-=1
                        if not self.held[name]:del self.held[name]
                    self.owner_counts[owner]-=1
                    if not self.owner_counts[owner]:del self.owner_counts[owner]
                    self.condition.notify_all()
