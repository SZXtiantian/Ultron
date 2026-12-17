import asyncio
import unittest
from test_harness import Domains as Base, BASE
from agentic.execution.harness.runtime import Runtime
from agentic.execution.harness.team import delegate, reserve, accept


@unittest.skipUnless(BASE,'needs pinned SDK')
class Team(unittest.IsolatedAsyncioTestCase):
    setUp = Base.setUp
    domain = Base.domain

    async def test_team(self):
        async def example(marker):
            old=self.domain()
            with self.store.edit(old.key) as (_,r):
                r.update(runtime_kind='offline-team',test_limit=12)
            rt=Runtime(self.store,old.key,old.lease,BASE)
            self.addAsyncCleanup(rt.dispose)
            try:
                await rt.start()
                result=await delegate(rt,[('planner','task',marker),('recovery','evidence','check')])
                print(rt.key,rt.session,result)
                self.assertEqual(result[0]['result']['advice'],marker)
                second=await delegate(rt,[('planner','task','again')])
                self.assertIn(marker,second[0]['result']['prior'])
                self.assertEqual(result[0]['session_id'],second[0]['session_id'])
                self.assertEqual(await delegate(rt,[]),[])
                await delegate(rt,[('verification','evidence','review')])
                with self.assertRaises(PermissionError):
                    reserve(rt,[('planner','open','arm')])
                with self.assertRaises(ValueError):
                    accept(rt,result)
                await rt.dispose()
                rt=Runtime(self.store,old.key,old.lease,BASE)
                self.addAsyncCleanup(rt.dispose)
                await rt.start()
                resumed=await delegate(rt,[('planner','scene','resume')])
                self.assertIn('again',resumed[0]['result']['prior'])
                return rt
            except Exception:
                print((rt.root/'worker.log').read_text()[-900:])
                raise
        a,b=await asyncio.gather(example('one'),example('two'))
        self.assertNotIn('one"',(b.root/'work/deliveries.jsonl').read_text())
        self.assertNotEqual(a.session,b.session)

    async def test_boundaries(self):
        a,b=self.domain(),self.domain()
        for rt in (a,b):
            with self.store.edit(rt.key) as (_,r):
                r.update(test_limit=4)
        with self.assertRaises(ValueError):
            reserve(a,[('planner','scene','x')]*3)
        with self.assertRaises(PermissionError):
            reserve(a,[('root','delegate','x')])
        item=reserve(a,[('planner','scene','view')])[0]
        other=reserve(b,[('recovery','task','help')])[0]
        with self.assertRaises(RuntimeError):
            reserve(a,[('planner','task','again')])
        for invalid in (other,dict(item,role='verification'),dict(item,session_id='other')):
            with self.assertRaises(ValueError):
                accept(a,[invalid])
        with self.store.edit(a.key) as (_,r):
            r['team']['planner']['deadline']=0
        with self.assertRaises(ValueError):
            accept(a,[item])
        with self.store.edit(b.key) as (_,r):
            r['desired']='CANCELLED'
        with self.assertRaises(RuntimeError):
            accept(b,[other])
        self.assertEqual(self.store.read(b.key)['test_calls'],1)

del Base
