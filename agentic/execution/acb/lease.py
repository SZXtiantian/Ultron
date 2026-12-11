"""Fencing operations run inside the parent record's writer transaction."""
import time
from uuid import uuid4
from agentic.sdk.errors import AgenticError
from .contracts import DORMANT


def require(row, token):
    if token!=(row['attempt_id'],row['agent_epoch']) or row['lease_until']<=time.time():
        raise AgenticError('stale_attempt','ACB lease expired or fenced')


def heartbeat(row, ttl):
    now=time.time()
    row.update(heartbeat_at=now,lease_until=now+ttl)


def acquire(row, owner, ttl):
    if row['lease_until']>time.time() or row['status'] in DORMANT:
        raise AgenticError('busy','ACB dormant or owned')
    row.update(owner=owner,attempt_id=uuid4().hex,agent_epoch=row['agent_epoch']+1)
    heartbeat(row,ttl)
    return row['attempt_id'],row['agent_epoch']
