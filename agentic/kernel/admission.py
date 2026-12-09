"""Select ready requests; atomically reserve a lane slot and all resources."""
from agentic.kernel.deadlines import bounded
import asyncio
import uuid
import math
from contextlib import asynccontextmanager
from dataclasses import asdict
from agentic.sdk.errors import AgenticError
from agentic.kernel.queues import configuration
from agentic.kernel.requests import claims,Request,RequestOwner,KINDS
from agentic.kernel.policies import select,arbitrate

class Admission:
    def __init__(self, resources, *, queues=None, policy='fifo', aging_s=5):
        self.resources = resources
        self.queues = configuration(queues, policy)
        self.policy, self.aging_s = policy, aging_s
        self.condition = asyncio.Condition()
        self.waiters, self.running, self.last_group = [], {}, {}
        self.session_running,self.kind_running,self.metrics={},{},{}
        self.last_queue=None

    def snapshot(self):
        return {name: {**asdict(config), 'running': self.running.get(name, 0),
                      'pending': sum(t['queue'] == name for t in self.waiters),
                      'kinds':{k:v for (q,k),v in self.kind_running.items() if q==name},
                      'sessions':{s:v for (q,s),v in self.session_running.items() if q==name},
                      'metrics':dict(self.metrics.get(name,{}))}
                for name, config in self.queues.items()}

    def feasible(self, ticket):
        lane = ticket['queue']
        return ((lane is None or self.running.get(lane, 0) < self.queues[lane].max_inflight)
                and (lane is None or self.session_running.get((lane,ticket['group']),0)<self.queues[lane].per_session_inflight)
                and (lane is None or self.kind_running.get((lane,ticket['kind']),0)<self.queues[lane].kind_limits.get(ticket['kind'],self.queues[lane].max_inflight))
                and self.resources.feasible(ticket))

    def winner(self):
        now = asyncio.get_running_loop().time()
        candidates = {}
        for index,ticket in enumerate(self.waiters):
            if ticket['all_names'].intersection(self.resources.quarantined) or not self.feasible(ticket): continue
            lane = ticket['queue']
            policy = self.queues[lane].policy if lane else self.policy
            earlier = self.waiters[:index]
            covered = self.resources.scopes.get(ticket['scope'], frozenset())
            # An App holding a phase lease must be allowed to finish that phase:
            # an outside request waiting on that very lease cannot block its child SDK call.
            prior=[p for p in earlier if not p['all_names'].intersection(self.resources.quarantined)
                   and not p['names'].intersection(covered)]
            if any(self.resources.conflicts(ticket,p) and (policy=='fifo' or now-p['time']>=self.aging_s)
                   for p in prior):
                continue
            candidates.setdefault(lane,[]).append(ticket)
        heads=[select(rows,policy=self.queues[lane].policy if lane else self.policy,
                      last_session=self.last_group.get(lane),now=now,aging_s=self.aging_s)
               for lane,rows in candidates.items()]
        return arbitrate(heads,last_queue=self.last_queue,now=now,aging_s=self.aging_s)

    @asynccontextmanager
    async def acquire(self, names, *, owner='', group='', scope=None, queue=None, key=None, on_wait=None,
                      kind='internal', acb_id=None, source='internal', wait_timeout=None):
        if queue is not None and queue not in self.queues: raise AgenticError('queue', 'Unknown request queue')
        if kind not in KINDS:raise AgenticError('queue','Invalid request kind')
        if wait_timeout is not None and (isinstance(wait_timeout,bool) or not isinstance(wait_timeout,(int,float)) or not math.isfinite(wait_timeout) or wait_timeout<=0):
            raise AgenticError('arguments','Invalid queue deadline')
        deadline=None if wait_timeout is None else asyncio.get_running_loop().time()+wait_timeout
        group=group or owner or 'internal'
        all_claims=claims(names)
        if any(c.mode=='capacity' and c.units>self.resources.capacity(c.name) for c in all_claims):
            raise AgenticError('resource_capacity','Request exceeds configured resource capacity')
        all_names = frozenset(c.name for c in all_claims)
        covered=self.resources.scopes.get(scope,frozenset())
        effective=tuple(c for c in all_claims if c.name not in covered)
        names = frozenset(c.name for c in effective)
        request=Request(key or uuid.uuid4().hex,RequestOwner(group or owner or 'internal',acb_id,source),queue,kind,all_claims)
        ticket = {'names': names, 'owner': owner, 'group': group, 'queue': queue,
                  'id': request.id, 'request':request, 'kind':kind,'claims':effective,
                  'scope': scope, 'all_names': all_names, 'time': asyncio.get_running_loop().time()}
        acquired = False
        stats=self.metrics.setdefault(queue,{'admitted':0,'completed':0,'abandoned':0,'rejected':0,'wait_s_total':0.,'run_s_total':0.})
        async with self.condition:
            if queue:
                config = self.queues[queue]
                if sum(t['queue'] == queue for t in self.waiters) >= config.max_pending or sum(
                        t['queue'] == queue and t['group'] == group for t in self.waiters) >= config.per_session_pending:
                    stats['rejected']+=1
                    raise AgenticError('queue_full', 'Scheduling queue pending limit reached', {'queue': queue})
            self.waiters.append(ticket)
            try:
                while True:
                    if deadline is not None and asyncio.get_running_loop().time()>=deadline:
                        raise AgenticError('queue_timeout','Request queue deadline exceeded')
                    bad = all_names.intersection(self.resources.quarantined)
                    if bad: raise AgenticError('resource_quarantined', 'Resource requires operator verification', {'resources': sorted(bad)})
                    if self.winner() is ticket:
                        self.resources.take(ticket)
                        self.running[queue] = self.running.get(queue, 0) + 1
                        self.session_running[(queue,group)]=self.session_running.get((queue,group),0)+1
                        self.kind_running[(queue,kind)]=self.kind_running.get((queue,kind),0)+1
                        self.last_group[queue] = group
                        self.last_queue=queue
                        acquired = True
                        started=asyncio.get_running_loop().time()
                        stats['admitted']+=1;stats['wait_s_total']+=started-ticket['time']
                        break
                    if on_wait:
                        on_wait('queue_capacity' if queue and self.running.get(queue, 0) >= self.queues[queue].max_inflight
                                else 'session_capacity' if queue and self.session_running.get((queue,group),0)>=self.queues[queue].per_session_inflight
                                else 'kind_capacity' if queue and self.kind_running.get((queue,kind),0)>=self.queues[queue].kind_limits.get(kind,self.queues[queue].max_inflight)
                                else 'resources' if not self.resources.feasible(ticket) else 'queue_policy')
                    interval=.1 if deadline is None else max(0.,min(.1,deadline-asyncio.get_running_loop().time()))
                    try: await bounded(self.condition.wait(), interval)
                    except asyncio.TimeoutError: pass
            finally:
                self.waiters.remove(ticket)
                if not acquired:stats['abandoned']+=1
                self.condition.notify_all()
        try: yield
        finally:
            if acquired:
                async with self.condition:
                    self.resources.release(ticket)
                    self.running[queue] -= 1
                    if not self.running[queue]: del self.running[queue]
                    for counters,item in ((self.session_running,(queue,group)),(self.kind_running,(queue,kind))):
                        counters[item]-=1
                        if not counters[item]:del counters[item]
                    stats['completed']+=1;stats['run_s_total']+=asyncio.get_running_loop().time()-started
                    self.condition.notify_all()
