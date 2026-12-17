import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

from agentic.execution.acb.store import ControlStore
from agentic.execution.harness.runtime import Runtime

BASE = os.getenv('ULTRON_HARNESS_BUILD')


@unittest.skipUnless(BASE, 'requires pinned offline CLI')
class Domains(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=BASE)
        self.addCleanup(tmp.cleanup)
        self.store = ControlStore(tmp.name)

    def domain(self):
        key = self.store.create(uuid4().hex,'test','echo',[],{})['acb_id']
        with self.store.edit(key) as (_,row):
            row.update(runtime_kind='offline',test_limit=2)
        lease = self.store.acquire(key,'test',60)
        rt = Runtime(self.store,key,lease,BASE)
        self.addAsyncCleanup(rt.dispose)
        return rt

    async def test_domains(self):
        a,b = self.domain(),self.domain()
        try:
            await asyncio.gather(a.start(),b.start())
            self.assertNotEqual(a.pid,b.pid)
            self.assertNotEqual(a.session,b.session)
            x,y = uuid4().hex,uuid4().hex
            replies = await asyncio.gather(a.run(x),b.run(y))
            print('sessions',a.pid,b.pid,replies)
            for rt,yes,no in ((a,x,y),(b,y,x)):
                log, = rt.root.rglob('session.v4.jsonl')
                self.assertIn(yes,log.read_text())
                self.assertNotIn(no,log.read_text())
            await a.dispose()
            await a.dispose()
            self.assertTrue((await b.run('continue'))['reply'])
            restored = Runtime(ControlStore(self.store.path.parent),a.key,a.lease,BASE)
            self.addAsyncCleanup(restored.dispose)
            await restored.start()
            self.assertEqual(restored.session,a.session)
            await restored.run('next')
            self.assertEqual(self.store.read(a.key)['test_calls'],2)
        except Exception:
            print((a.root/'worker.log').read_text()[-1200:])
            raise

    async def test_fence_crash_and_heartbeat(self):
        import signal
        from agentic.execution.acb.lease import heartbeat
        from agentic.sdk.errors import AgenticError
        a,b = self.domain(),self.domain()
        await asyncio.gather(a.start(),b.start())
        os.kill(a.pid,signal.SIGSTOP)
        pending = asyncio.create_task(a.run('slow'))
        delays = []
        for _ in range(5):
            start = time.monotonic()
            await asyncio.sleep(.02)
            with self.store.edit(b.key,lease=b.lease) as (_,row):
                heartbeat(row,60)
            delays.append(time.monotonic()-start-.02)
        print('max heartbeat drift seconds',max(delays))
        self.assertLess(max(delays),.5)
        self.assertTrue(await b.run('live'))
        self.assertFalse(pending.done())
        with self.store.edit(a.key) as (_,row):
            row['agent_epoch'] += 1
        os.kill(a.pid,signal.SIGCONT)
        with self.assertRaises(AgenticError):
            await pending
        os.kill(a.pid,signal.SIGKILL)
        await asyncio.wait_for(a.dispose(),5)
        self.assertTrue(await b.run('still live'))
        with self.assertRaisesRegex(RuntimeError,'quota'):
            await b.run('over budget')

    async def test_wrong_session_and_directory(self):
        a,b = self.domain(),self.domain()
        await a.start()
        await a.run('private')
        with self.store.edit(b.key) as (_,row):
            from agentic.execution.harness.runtime import BUILD
            row.update(root_session_id=a.session,home_ref=b.key,harness_build=BUILD)
        with self.assertRaises(RuntimeError):
            await b.start()
        (b.root/'escape').symlink_to(a.root)
        with self.assertRaises(ValueError):
            b.prepare()
        from unittest.mock import patch
        with patch('agentic.execution.harness.runtime.PINS',{'package.json':'bad'}):
            with self.assertRaises(ValueError):
                a.prepare()

    async def test_cancel_start_and_stall(self):
        import signal
        a,b = self.domain(),self.domain()
        start = asyncio.create_task(a.start())
        while not a.proc and not start.done():
            await asyncio.sleep(.005)
        start.cancel()
        await asyncio.gather(start,return_exceptions=True)
        await asyncio.wait_for(a.dispose(),5)
        self.assertIsNotNone(a.proc.returncode)
        await b.start()
        os.kill(b.pid,signal.SIGSTOP)
        await asyncio.wait_for(b.dispose(),5)
        self.assertIsNotNone(b.proc.returncode)

    async def test_manager(self):
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock
        from agentic.execution.acb.manager import ACBManager
        kernel = NS(config=NS(root=self.store.path.parent),tasks=NS(scopes={}),
                    scheduler=NS(close_task=AsyncMock()),graphs={},world=None)
        manager = ACBManager(kernel)
        manager.agent.history = lambda key: []
        key = manager.store.create('a','b','echo',[],{})['acb_id']
        with manager.store.edit(key) as (_,row):
            row.update(runtime_kind='offline',test_message='hello',test_limit=1)
        await manager.run(key)
        r = manager.store.read(key)
        self.assertEqual(r['status'],'WAITING_HUMAN')
        self.assertEqual(r.get('test_calls'),1,r.get('error'))
        self.assertEqual(r['runtime_status'],'closed')

    async def test_os_boundary(self):
        a,b = self.domain(),self.domain()
        await b.start()
        check = """
import os,sys,socket,signal
from agentic.execution.harness.isolation import restrict
restrict(sys.argv[1], ['/usr'])
for f in (lambda: os.listdir(sys.argv[2]), lambda: socket.socket(),
          lambda: os.kill(int(sys.argv[3]),signal.SIGCONT)):
    try:
        f()
    except PermissionError:
        continue
    raise AssertionError('isolation failed')
"""
        import sys
        proc = await asyncio.create_subprocess_exec(sys.executable,'-c',check,
                                                    str(a.root),str(b.root),str(b.pid))
        self.assertEqual(await proc.wait(),0)
