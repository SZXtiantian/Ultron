"""Queue admission acceptance tests. All backends are synthetic or host-only."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from agentic.config import initialize, Config
from agentic.kernel.catalog import Catalog, Capability
from agentic.kernel.resources import Resources
from agentic.kernel.scheduler import Scheduler
from agentic.kernel.runtime import Kernel
from agentic.kernel.queues import DOMAINS, configuration
from agentic.sdk.errors import AgenticError

async def until(test):
    async def poll():
        while not test(): await asyncio.sleep(.005)
    await asyncio.wait_for(poll(), 3)

class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_distinct_lanes_overlap_but_shared_physical_resources_do_not(self):
        resources=Resources()
        async with resources.acquire(['arm'],queue='manipulation',owner='a'):
            async with resources.acquire(['gpu'],queue='model',owner='b'):
                self.assertEqual(resources.admission.snapshot()['model']['running'],1)
            entered=asyncio.Event()
            async def navigation():
                async with resources.acquire(['arm','base'],queue='navigation',owner='c'):entered.set()
            job=asyncio.create_task(navigation());await until(lambda:len(resources.waiters)==1)
            self.assertFalse(entered.is_set());self.assertNotIn('base',resources.held)
        await job;self.assertTrue(entered.is_set());self.assertFalse(resources.held)

    async def test_two_registered_inference_workers_share_gpu_admission(self):
        from agentic.kernel.services.discovery import Discovery
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp:
            catalog=Catalog()
            config=SimpleNamespace(root=Path(temp),robot={'backend':'ladder'},
                 vision={'geometry_python':'python','grasp_backend':'graspgenx','instance_segmenter':'sam3'})
            Discovery(SimpleNamespace(catalog=catalog,config=config))
            grasp=catalog.capabilities['grasp.plan']
            locate=catalog.capabilities['perception.locate']
            self.assertFalse(locate.resource_resolver({'backend':'grabcut'}).resources)
            claims=locate.resource_resolver({}).resources
            self.assertEqual([c.name for c in claims],['compute.gpu.local'])
            resources=Resources(queues={'perception':{'max_inflight':2}})
            entered=asyncio.Event()
            async def other():
                async with resources.acquire(grasp.resource_resolver({}).resources,queue=grasp.queue,owner='second'):
                    entered.set()
            async with resources.acquire(claims,queue=locate.queue,owner='first'):
                job=asyncio.create_task(other())
                await until(lambda:len(resources.waiters)==1)
                self.assertFalse(entered.is_set())
            await job
            self.assertTrue(entered.is_set())

    async def test_lane_capacity_is_independent_of_resource_capacity(self):
        resources=Resources(queues={'model':{'max_inflight':1}})
        async with resources.acquire(['provider.a'],queue='model',owner='a'):
            async def job():
                async with resources.acquire(['provider.b'],queue='model',owner='b'):pass
            waiting=asyncio.create_task(job());await until(lambda:len(resources.waiters)==1)
            self.assertNotIn('provider.b',resources.held)
            waiting.cancel();await asyncio.gather(waiting,return_exceptions=True)
        self.assertFalse(resources.waiters);self.assertFalse(resources.admission.running)

    async def test_same_lane_can_use_two_independent_backends(self):
        resources=Resources(queues={'model':{'max_inflight':2}})
        async with resources.acquire(['provider.a'],queue='model',owner='a'):
            async with resources.acquire(['provider.b'],queue='model',owner='b'):
                self.assertEqual(resources.admission.snapshot()['model']['running'],2)

    async def test_queue_full_and_per_session_pending_limit(self):
        resources=Resources(queues={'model':{'max_inflight':1,'max_pending':2,'per_session_pending':1}})
        async with resources.acquire(['a'],queue='model',owner='a',group='initial'):
            async def wait(owner):
                async with resources.acquire(['b'],queue='model',owner=owner,group='session'):pass
            one=asyncio.create_task(wait('one'));await until(lambda:len(resources.waiters)==1)
            with self.assertRaises(AgenticError) as raised: await wait('two')
            self.assertEqual(raised.exception.code,'queue_full')
            one.cancel();await asyncio.gather(one,return_exceptions=True)

    async def test_phase_child_bypasses_external_request_blocked_by_its_phase(self):
        resources=Resources()
        async with resources.acquire(['arm'],owner='phase'):
            resources.scopes['phase']=frozenset({'arm'})
            async def outsider():
                async with resources.acquire(['arm'],queue='manipulation',owner='outside'):pass
            job=asyncio.create_task(outsider());await until(lambda:len(resources.waiters)==1)
            async def child():
                async with resources.acquire(['arm'],queue='manipulation',owner='child',scope='phase'):pass
            await asyncio.wait_for(child(),1)
            self.assertEqual(resources.held,{'arm':1})
            resources.scopes.pop('phase')
        await job

    async def test_quarantine_applies_even_inside_an_inherited_scope(self):
        resources=Resources();resources.scopes['phase']=frozenset({'arm'})
        resources.quarantine(['arm'],'unknown')
        with self.assertRaises(AgenticError):
            async with resources.acquire(['arm'],queue='manipulation',scope='phase'):pass
        self.assertFalse(resources.waiters)

    async def test_per_lane_fair_rotation(self):
        resources=Resources(queues={'model':{'max_inflight':1,'policy':'fair'}},aging_s=10)
        order=[]
        async def run(key,group):
            async with resources.acquire(['provider'],queue='model',owner=key,group=group):order.append(key)
        async with resources.acquire(['provider'],queue='model',group='a'):
            jobs=[asyncio.create_task(run(k,g)) for k,g in [('a1','a'),('a2','a'),('b1','b')]]
            await until(lambda:len(resources.waiters)==3)
        await asyncio.gather(*jobs);self.assertEqual(order,['b1','a1','a2'])

    async def test_aging_prevents_fair_rotation_from_skipping_old_request(self):
        resources=Resources(queues={'model':{'policy':'fair'}},aging_s=.01)
        order=[]
        async def run(key,group):
            async with resources.acquire(['provider'],queue='model',owner=key,group=group):order.append(key)
        async with resources.acquire(['provider'],queue='model',group='a'):
            a=asyncio.create_task(run('a','a'));await until(lambda:len(resources.waiters)==1)
            await asyncio.sleep(.02)
            b=asyncio.create_task(run('b','b'));await until(lambda:len(resources.waiters)==2)
        await asyncio.gather(a,b);self.assertEqual(order,['a','b'])

    async def test_invalid_queue_config_is_rejected(self):
        for values in ({'typo':{}},{'model':{'policy':'rr'}},{'model':{'max_inflight':True}},{'storage':{'max_pending':0}}):
            with self.assertRaises(AgenticError):configuration(values)

class DomainKernelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=initialize(Path(self.temp.name))
        self.kernel=Kernel(Config(self.root));await self.kernel.start()
    async def asyncTearDown(self):await self.kernel.stop();self.temp.cleanup()
    async def done(self,row):
        await until(lambda:self.kernel.tasks.report(row['id'])['done'])
        return self.kernel.tasks.report(row['id'])['report']

    async def test_scoped_memory_typed_sdk_roundtrip_and_no_chat_history_side_effect(self):
        source='async def main(sdk, apps):\n    a = await sdk.memory.remember("photo", "PNG")\n    return await sdk.memory.search("photo")\n'
        report=await self.done(self.kernel.tasks.submit(source,conversation_id='alice'))
        self.assertTrue(report['ok'],report);self.assertEqual(report['result']['entries'][0]['value'],'PNG')
        self.assertTrue(all(op['queue']=='memory' and op['queue_wait_s']>=0 for op in report['operations']))
        other=await self.done(self.kernel.tasks.submit('async def main(sdk, apps):\n    return await sdk.memory.search("")',conversation_id='bob'))
        self.assertEqual(other['result']['entries'],[])
        forget=await self.done(self.kernel.tasks.submit('async def main(sdk, apps):\n    return await sdk.memory.forget("photo")',conversation_id='alice'))
        self.assertTrue(forget['result']['deleted']);self.assertFalse((self.root/'var/conversations').exists())

    async def test_client_memory_retrieval_uses_lane_without_creating_acb(self):
        from agentic.kernel.identity import identity
        token=identity.set({'session':'alice','source':'test'})
        try:await self.kernel.memory.remember('photo','PNG')
        finally:identity.reset(token)
        result=await self.kernel.gateway.dispatch({'token':self.kernel.token,'method':'memory_search','conversation_id':'alice','query':'photo'})
        self.assertEqual(result['entries'][0]['value'],'PNG');self.assertFalse(self.kernel.tasks.records)

    async def test_client_and_sdk_models_share_admission_and_cancel_without_provider_io(self):
        scheduler=self.kernel.scheduler
        async with scheduler.resources.acquire(['llm'],owner='test'):
            row=self.kernel.models.start([{'role':'user','content':'hello'}],'alice',purpose='compaction')
            key=row['id'];await until(lambda:len(scheduler.resources.waiters)==1)
            pending=scheduler.resources.waiters[0]
            self.assertEqual(pending['queue'],'model');self.assertEqual(pending['group'],'alice')
            self.kernel.models.cancel(key);await until(lambda:self.kernel.models.requests[key]['job'].done())
            self.assertNotIn('pid',self.kernel.models.requests[key])
        self.assertFalse(scheduler.resources.held);self.assertFalse(scheduler.resources.waiters)

    async def test_unimplemented_lanes_are_visible_and_disabled(self):
        result=await self.kernel.gateway.dispatch({'token':self.kernel.token,'method':'resources'})
        self.assertEqual(set(result['queues']),set(DOMAINS))
        for key in ('disembodied','storage','navigation'):self.assertFalse(result['queues'][key]['enabled'])
        self.assertTrue(result['queues']['memory']['enabled'])
        self.assertEqual(self.kernel.catalog.get('robot.snapshot').queue,'perception')
        self.assertEqual(self.kernel.catalog.get('robot.plan_relative_move').queue,'manipulation')
        self.assertIsNone(self.kernel.catalog.get('system.sleep').queue)

class OperationTests(unittest.IsolatedAsyncioTestCase):
    async def test_dependencies_do_not_occupy_queue_slots(self):
        gate=asyncio.Event()
        async def handler():await gate.wait();return {}
        catalog=Catalog();catalog.register(Capability('test','test',(),handler,lambda p:p,queue='model'))
        scheduler=Scheduler(catalog)
        one=scheduler.submit('a','test',{});two=scheduler.submit('a','test',{},after=[one])
        await until(lambda:scheduler.operations[one].state=='running')
        self.assertEqual(scheduler.admission.snapshot()['model']['running'],1)
        self.assertEqual(scheduler.admission.snapshot()['model']['pending'],0)
        self.assertIsNone(scheduler.operations[two].ready_at)
        gate.set();await asyncio.gather(*scheduler.jobs.values());await scheduler.shutdown()

    async def test_queue_timeout_does_not_dispatch_or_quarantine_motion(self):
        async def forbidden():raise AssertionError('must not dispatch')
        catalog=Catalog();catalog.register(Capability('test','test',('arm',),forbidden,lambda p:p,motion=True,queue='manipulation'))
        scheduler=Scheduler(catalog,allow_motion=True,require_motion_confirmation=False,queue_timeout=.02)
        async with scheduler.resources.acquire(['arm'],owner='holder'):
            key=scheduler.submit('a','test',{});await scheduler.jobs[key]
        self.assertEqual(scheduler.operations[key].error['code'],'queue_timeout')
        self.assertIsNone(scheduler.operations[key].started_at);self.assertFalse(scheduler.resources.quarantined)

    async def test_quarantine_precedes_release_to_another_lane(self):
        entered=asyncio.Event();release=asyncio.Event();called=[]
        async def bad():entered.set();await release.wait();raise RuntimeError('unknown physical state')
        async def forbidden():called.append(True);return {}
        catalog=Catalog()
        catalog.register(Capability('bad','test',('base',),bad,lambda p:p,motion=True,queue='manipulation'))
        catalog.register(Capability('nav','test',('base',),forbidden,lambda p:p,motion=True,queue='navigation'))
        scheduler=Scheduler(catalog,allow_motion=True,require_motion_confirmation=False)
        first=scheduler.submit('a','bad',{});await entered.wait()
        second=scheduler.submit('b','nav',{});await until(lambda:bool(scheduler.resources.waiters))
        release.set();await asyncio.gather(*scheduler.jobs.values())
        self.assertFalse(called);self.assertEqual(scheduler.operations[second].error['code'],'resource_quarantined')

    async def test_execution_deadline_starts_after_queue_wait(self):
        async def fast():await asyncio.sleep(.01);return {}
        catalog=Catalog();catalog.register(Capability('test','test',('x',),fast,lambda p:p,queue='model'))
        scheduler=Scheduler(catalog)
        async with scheduler.resources.acquire(['x'],owner='holder'):
            key=scheduler.submit('a','test',{},timeout=.1);await asyncio.sleep(.2)
        await scheduler.jobs[key]
        self.assertEqual(scheduler.operations[key].state,'succeeded')
        self.assertGreater(scheduler.operations[key].queue_wait_s,.1)
