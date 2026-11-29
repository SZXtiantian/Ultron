"""Atomic resource acquisition; FIFO among conflicting callers."""
import asyncio
from contextlib import asynccontextmanager

class Resources:
    def __init__(self):
        self.condition = asyncio.Condition()
        self.held = set()
        self.waiters = []

    @asynccontextmanager
    async def acquire(self, names):
        names = frozenset(names)
        ticket = (object(), names)
        acquired = False
        async with self.condition:
            self.waiters.append(ticket)
            try:
                def ready():
                    earlier = self.waiters[:self.waiters.index(ticket)]
                    return not names.intersection(self.held) and not any(names.intersection(n) for _, n in earlier)
                await self.condition.wait_for(ready)
                self.held.update(names)
                acquired = True
            finally:
                self.waiters.remove(ticket)
                self.condition.notify_all()
        try:
            yield
        finally:
            if acquired:
                async with self.condition:
                    self.held.difference_update(names)
                    self.condition.notify_all()

