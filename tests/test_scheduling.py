"""Concurrent Kernel/worker integration and cancellation tests; mock hardware only."""
import asyncio,json,os,tempfile,unittest
from pathlib import Path
from agentic.config import Config,initialize,private_write
from agentic.kernel.runtime import Kernel
from agentic.kernel.tasks import TERMINAL
from agentic.kernel.resources import Resources
from agentic.kernel.scheduler import Scheduler
from agentic.kernel.catalog import Catalog,Capability
from agentic.execution.compiler import compile_policy
from agentic.protocol.transport import Transport
from agentic.sdk.errors import AgenticError

SLEEP='async def main(sdk, apps):\n    return await sdk.system.sleep(0.6)\n'
INFO='async def main(sdk, apps):\n    return await sdk.system.info()\n'
async def until(predicate,seconds=8):
    async def wait():
        while not predicate():await asyncio.sleep(.01)
    await asyncio.wait_for(wait(),seconds)

class KernelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=initialize(Path(self.temp.name))
        self.config=Config(self.root);self.config.kernel['max_workers']=2
        self.kernel=Kernel(self.config);self.endpoint=await self.kernel.start();self.admin=Transport(self.endpoint)
        private_write(self.root/'var/run/kernel.json',json.dumps(self.endpoint))
    async def asyncTearDown(self):await self.kernel.stop();self.temp.cleanup()
    async def done(self,key):
        await until(lambda:self.kernel.tasks.load(key)['state'] in TERMINAL)
        return self.kernel.tasks.report(key)['report']
    async def test_two_conversations_run_and_cancel_independently(self):
        a=self.kernel.tasks.submit(SLEEP,conversation_id='a');b=self.kernel.tasks.submit(SLEEP,conversation_id='b')
        await until(lambda:len([o for o in self.kernel.scheduler.operations.values() if o.state=='running'])==2)
        self.assertEqual({o.owner['acb_id'] for o in self.kernel.scheduler.operations.values()},{a['id'],b['id']})
        self.kernel.tasks.stop_conversation('a')
        self.assertEqual((await self.done(a['id']))['state'],'cancelled')
        self.assertTrue((await self.done(b['id']))['ok'])
        self.assertFalse(self.kernel.scheduler.resources.held)
    async def test_explicit_parallel_calls_have_runtime_dag_and_branch_is_not_run(self):
        source='async def main(sdk, apps):\n    a = await sdk.submit(sdk.system.sleep(0.2))\n    b = await sdk.submit(sdk.system.sleep(0.2))\n    if False:\n        return await sdk.robot.snapshot()\n    return {"a": await sdk.wait(a), "b": await sdk.wait(b)}\n'
        row=self.kernel.tasks.submit(source)
        report=await self.done(row['id']);self.assertTrue(report['ok'],report)
        operations=report['operations'];self.assertEqual(len(operations),2)
        self.assertLess(max(o['started_at'] for o in operations),min(o['finished_at'] for o in operations))
        graph=self.kernel.tasks.load(row['id'])
        self.assertEqual(len(graph['operation_graph']),2)
        self.assertTrue(all(o['source_node'] for o in operations))
        self.assertTrue(any(n['state']=='skipped' for n in graph['graph']['nodes']))
    async def test_await_order_is_preserved(self):
        row=self.kernel.tasks.submit('async def main(sdk, apps):\n    a = await sdk.system.sleep(0.05)\n    b = await sdk.system.sleep(0.05)\n    return b\n')
        report=await self.done(row['id']);a,b=report['operations'];self.assertGreaterEqual(b['started_at'],a['finished_at'])
    async def test_duplicate_submission_is_idempotent_and_different_source_rejected(self):
        a=self.kernel.tasks.submit(INFO,request_id='same');b=self.kernel.tasks.submit(INFO,request_id='same')
        self.assertEqual(a['id'],b['id'])
        with self.assertRaises(AgenticError):self.kernel.tasks.submit(SLEEP,request_id='same')
        await self.done(a['id'])
    async def test_queued_replacement_and_started_rejection_are_atomic(self):
        first=self.kernel.tasks.submit(SLEEP);second=self.kernel.tasks.submit(SLEEP)
        await until(lambda:len([r for r in self.kernel.tasks.active() if r['state']=='running'])==2)
        old=self.kernel.tasks.submit(INFO,conversation_id='c')
        new=self.kernel.tasks.submit(INFO,conversation_id='c',replace=old['id'])
        self.assertEqual((await self.done(old['id']))['state'],'cancelled')
        with self.assertRaises(AgenticError):self.kernel.tasks.submit(INFO,replace=first['id'])
        self.assertTrue((await self.done(new['id']))['ok'])
    async def test_stop_fence_rejects_late_unacknowledged_submission(self):
        epoch=self.kernel.tasks.epoch_for('a')
        self.kernel.tasks.stop_conversation('a')
        with self.assertRaises(AgenticError):self.kernel.tasks.submit(INFO,conversation_id='a',conversation_epoch=epoch)
        row=self.kernel.tasks.submit(INFO,conversation_id='a',conversation_epoch=self.kernel.tasks.epoch_for('a'))
        self.assertTrue((await self.done(row['id']))['ok'])

    async def test_task_dependency_failure_blocks_followup(self):
        a=self.kernel.tasks.submit(SLEEP);self.kernel.tasks.cancel(a['id'])
        b=self.kernel.tasks.submit(INFO,after=[a['id']])
        result=await self.done(b['id']);self.assertFalse(result['ok']);self.assertEqual(result['error']['code'],'dependency_failed')
        self.assertFalse(result['operations'])
    async def test_worker_has_no_admin_permission_and_credentials_are_revoked(self):
        a=self.kernel.tasks.submit(SLEEP);await until(lambda:self.kernel.tasks.load(a['id'])['state']=='running')
        record=self.kernel.tasks.load(a['id']);identity={'id':a['id'],'secret':record['secret']}
        worker=Transport({**self.endpoint,'token':identity['secret']},identity)
        with self.assertRaises(AgenticError):await worker.request('cancel_task',acb_id=a['id'])
        self.kernel.tasks.cancel(a['id']);await self.done(a['id'])
        with self.assertRaises(AgenticError):await worker.request('submit',capability='system.info',params={})
    async def test_events_are_ordered_scoped_and_resume_by_cursor(self):
        a=self.kernel.tasks.submit(INFO,conversation_id='a');b=self.kernel.tasks.submit(INFO,conversation_id='b')
        await self.done(a['id']);await self.done(b['id'])
        batch=self.kernel.tasks.read_events(0,'a');self.assertTrue(batch['events'])
        self.assertTrue(all(e['conversation_id']=='a' for e in batch['events']))
        self.assertEqual(sorted(e['seq'] for e in batch['events']),[e['seq'] for e in batch['events']])
        self.assertEqual(self.kernel.tasks.read_events(batch['cursor'],'a')['events'],[])
    async def test_app_phase_scope_releases_after_read(self):
        app=self.root/'apps/scope_probe'
        app.mkdir()
        (app/'app.toml').write_text('id="scope_probe"\ndescription="Resource test"\nparameters=[]\n[resource_scopes]\nread=["robot.arm","robot.gripper"]\n')
        (app/'main.py').write_text('async def run(sdk,context=None):\n    async with context.scope(sdk,"read"):\n        return await sdk.robot.gripper_state()\n')
        row=self.kernel.tasks.submit('async def main(sdk, apps):\n    return await apps.run("scope_probe")\n')
        report=await self.done(row['id']);self.assertTrue(report['ok'],report)
        self.assertFalse(self.kernel.tasks.scopes);self.assertFalse(self.kernel.scheduler.resources.held)
    @unittest.skipUnless(os.name=='posix','Linux process-group acceptance')
    async def test_cancellation_reaps_worker_and_owned_descendant(self):
        app=self.root/'apps/child_test';app.mkdir()
        (app/'app.toml').write_text('id="child_test"\ndescription="Owned process cancellation test"\nparameters=[]\n')
        (app/'main.py').write_text('import subprocess,sys\nasync def run(sdk,context=None):\n    child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"])\n    context.save("'+('c'*32)+'",{"pid":child.pid})\n    return await sdk.system.sleep(60)\n')
        row=self.kernel.tasks.submit('async def main(sdk, apps):\n    return await apps.run("child_test")')
        path=self.root/'var/data/apps/child_test'/('c'*32+'.json')
        await until(path.exists)
        child=json.loads(path.read_text())['pid'];worker=self.kernel.tasks.load(row['id'])['pid']
        self.kernel.tasks.cancel(row['id']);await self.done(row['id'])
        def alive(pid):
            path=Path('/proc')/str(pid)/'stat'
            return path.exists() and path.read_text().split()[2] not in ('Z','X')
        await until(lambda:not alive(child) and not alive(worker))
        self.assertFalse(self.kernel.scheduler.resources.held)

    async def test_restart_marks_interruption_and_never_resumes(self):
        key='f'*32
        private_write(self.root/'var/tasks'/key/'acb.json',json.dumps({'id':key,'state':'running','last_motion_resources':['robot.arm']}))
        other=Kernel(self.config)
        self.assertEqual(other.tasks.load(key)['state'],'interrupted')
        self.assertIn('robot.arm',other.scheduler.resources.quarantined)
        self.assertFalse(other.tasks.jobs)

class ResourceTests(unittest.IsolatedAsyncioTestCase):
    async def order(self,policy):
        resource=Resources(policy=policy,aging_s=10);order=[];release=asyncio.Event()
        async def hold():
            async with resource.acquire(['arm'],owner='initial',group='a'):await release.wait()
        async def job(key,group):
            async with resource.acquire(['arm'],owner=key,group=group):order.append(key);await asyncio.sleep(0)
        first=asyncio.create_task(hold());await until(lambda:bool(resource.held))
        jobs=[asyncio.create_task(job(k,g)) for k,g in [('a1','a'),('a2','a'),('b1','b')]]
        await until(lambda:len(resource.waiters)==3);release.set();await asyncio.gather(first,*jobs)
        return order
    async def test_fifo_and_fair_are_distinct_and_conflicts_never_overlap(self):
        self.assertEqual(await self.order('fifo'),['a1','a2','b1'])
        self.assertEqual(await self.order('fair'),['b1','a1','a2'])
    async def test_capacity_atomic_acquisition_and_waiter_cancellation(self):
        r=Resources(capacities={'gpu':2});entered=asyncio.Event();release=asyncio.Event()
        async def holder():
            async with r.acquire(['gpu'],owner='a'):entered.set();await release.wait()
        first=asyncio.create_task(holder());await entered.wait()
        async with r.acquire(['gpu','camera'],owner='b'):
            self.assertEqual(r.held,{'gpu':2,'camera':1})
        async def wait():
            async with r.acquire(['gpu','arm'],owner='c'):await release.wait()
        second=asyncio.create_task(wait());await until(lambda:r.held.get('arm')==1)
        async def blocked():
            async with r.acquire(['gpu','arm'],owner='d'):pass
        waiting=asyncio.create_task(blocked());await until(lambda:bool(r.waiters));waiting.cancel();await asyncio.gather(waiting,return_exceptions=True)
        self.assertFalse(r.waiters);release.set();await asyncio.gather(first,second);self.assertFalse(r.held)
    async def test_unknown_physical_completion_quarantines_resource(self):
        started=asyncio.Event()
        async def motion():started.set();await asyncio.sleep(60)
        catalog=Catalog();catalog.register(Capability('test.motion','test',('arm',),motion,lambda p:p,motion=True))
        scheduler=Scheduler(catalog,allow_motion=True,require_motion_confirmation=False)
        key=scheduler.submit('a','test.motion',{});await started.wait();await scheduler.close_task('a')
        self.assertEqual(scheduler.get('a',key)['state'],'cancelled');self.assertIn('arm',scheduler.resources.quarantined)
        with self.assertRaises(AgenticError):
            async with scheduler.resources.acquire(['arm']):pass
    async def test_cancel_before_motion_does_not_quarantine(self):
        async def motion():raise AssertionError('Must not run')
        catalog=Catalog();catalog.register(Capability('test.motion','test',('arm',),motion,lambda p:p,motion=True))
        scheduler=Scheduler(catalog,allow_motion=True)
        scheduler.submit('a','test.motion',{});await asyncio.sleep(0);await scheduler.close_task('a')
        self.assertFalse(scheduler.resources.quarantined)

class CompilerTests(unittest.TestCase):
    def test_invalid_source_is_rejected_before_any_graph(self):
        with self.assertRaises(AgenticError):compile_policy('import os')
