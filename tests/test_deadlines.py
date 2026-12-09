"""Stop/notification race regression, including Python 3.10's wait_for behavior."""
import asyncio
import unittest
from agentic.kernel.deadlines import bounded
from agentic.kernel.resources import Resources

class DeadlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_completion_and_caller_cancel_same_turn_never_consume_stop(self):
        future=asyncio.get_running_loop().create_future();dispatched=[]
        async def parent():
            await bounded(future,30);dispatched.append(True)
        task=asyncio.create_task(parent());await asyncio.sleep(0)
        future.set_result(True);task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        self.assertTrue(task.cancelled());self.assertFalse(dispatched)

    async def test_timeout_drains_child_cleanup_before_returning(self):
        cleaning=asyncio.Event();release=asyncio.Event()
        async def child():
            try:await asyncio.sleep(60)
            finally:cleaning.set();await release.wait()
        task=asyncio.create_task(bounded(child(),.01))
        await asyncio.wait_for(cleaning.wait(),1);self.assertFalse(task.done())
        release.set()
        with self.assertRaises(asyncio.TimeoutError):await task

    async def test_caller_cancel_drains_child_before_returning(self):
        running=asyncio.Event();cleaning=asyncio.Event();release=asyncio.Event()
        async def child():
            try:running.set();await asyncio.sleep(60)
            finally:cleaning.set();await release.wait()
        task=asyncio.create_task(bounded(child(),30));await running.wait();task.cancel()
        await asyncio.wait_for(cleaning.wait(),1);self.assertFalse(task.done())
        release.set();await asyncio.gather(task,return_exceptions=True)
        self.assertTrue(task.cancelled())

    async def test_resource_notification_and_stop_do_not_dispatch_or_leak_a_lease(self):
        resources=Resources();dispatched=[]
        held=resources.acquire(['arm'],owner='holder');await held.__aenter__()
        async def pending():
            async with resources.acquire(['arm'],owner='pending',wait_timeout=1):dispatched.append(True)
        task=asyncio.create_task(pending())
        while not resources.waiters:await asyncio.sleep(.001)
        await held.__aexit__(None,None,None);task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        self.assertTrue(task.cancelled());self.assertFalse(dispatched)
        self.assertFalse(resources.held);self.assertFalse(resources.waiters)
        self.assertFalse(resources.owner_counts);self.assertFalse(resources.admission.running)
