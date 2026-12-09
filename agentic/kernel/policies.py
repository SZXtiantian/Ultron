"""Queue-local selection and cross-queue arbitration are separate decisions."""
from agentic.kernel.queues import DOMAINS

def select(candidates, *, policy, last_session, now, aging_s):
    if not candidates:return None
    aged=[t for t in candidates if now-t['time']>=aging_s]
    if aged:return aged[0]
    if policy=='fair':return next((t for t in candidates if t['group']!=last_session),candidates[0])
    return candidates[0]

def arbitrate(heads, *, last_queue, now, aging_s):
    if not heads:return None
    aged=[t for t in heads if now-t['time']>=aging_s]
    if aged:return min(aged,key=lambda t:t['time'])
    # Equal queue rotation. Domain-independent resources can all be admitted on
    # subsequent event-loop turns; this is not CPU/hardware preemption.
    ring=(*DOMAINS,None)
    start=(ring.index(last_queue)+1)%len(ring)
    order={ring[(start+i)%len(ring)]:i for i in range(len(ring))}
    return min(heads,key=lambda t:order[t['queue']])
