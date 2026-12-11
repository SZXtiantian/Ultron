"""Unified SDK binding, access modes, request ownership and admission semantics."""
import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from agentic.adapters.robot_ladder import LadderRobot
from agentic.kernel.requests import ResourceClaim as Claim
from agentic.kernel.resources import Resources
from agentic.kernel.bindings import PROFILES,check_profiles
from agentic.kernel.catalog import Catalog,builtin
from agentic.kernel.queues import configuration,domain_for
from agentic.kernel.scheduler import Scheduler
from agentic.sdk.contracts import CONTRACTS
from agentic.sdk.errors import AgenticError

async def until(predicate):
    async def poll():
        while not predicate():await asyncio.sleep(.005)
    await asyncio.wait_for(poll(),2)

class BindingTests(unittest.TestCase):
    def test_ladder_catalog_publishes_the_bound_camera_and_arm(self):
        catalog = Catalog()
        LadderRobot(SimpleNamespace(root=Path('.'))).register(catalog)
        rows = {row['name']: row for row in catalog.describe()}
        self.assertEqual(set(rows), {'robot.' + name for name in (
            'snapshot', 'point_cloud', 'pixel_to_base', 'status', 'arm_pose',
            'move_tip', 'gripper_state', 'set_gripper')})
        self.assertIn('JPEG', rows['robot.snapshot']['description'])
        self.assertIn('fingertip', rows['robot.arm_pose']['description'])
        self.assertEqual(rows['robot.move_tip']['sdk_method'], 'sdk.robot.move_tip')
        generic = builtin('robot.snapshot', (), None)
        self.assertEqual(generic.describe()['description'], CONTRACTS['robot.snapshot'].description)

    def test_every_sdk_has_an_explicit_profile_and_unknown_names_never_infer_a_queue(self):
        check_profiles();self.assertEqual(set(PROFILES),set(CONTRACTS))
        with self.assertRaises(AgenticError):domain_for('robot.future_method')

    def test_catalog_exposes_both_logical_profile_and_physical_claims(self):
        async def handler():pass
        capability=builtin('robot.snapshot',(Claim('robot.camera'),),handler)
        row=capability.describe()
        self.assertEqual(row['queue'],'perception');self.assertEqual(row['kind'],'artifact')
        self.assertEqual(row['resources'],('robot.camera',))
        self.assertEqual(row['resource_claims'],[{'name':'robot.camera','mode':'exclusive','units':1}])
        json.dumps(row)

    def test_invalid_claims_and_limits_fail_before_dispatch(self):
        for values in [('gpu','bogus',1),('gpu','capacity',True),('gpu','shared',2),('../arm','exclusive',1)]:
            with self.assertRaises(AgenticError):Claim(*values)
        for values in ({'model':{'per_session_inflight':False}}, {'manipulation':{'kind_limits':{'bad':1}}},
                       {'model':{'kind_limits':{'query':0}}}):
            with self.assertRaises(AgenticError):configuration(values)
        self.assertEqual(configuration({'manipulation':{'kind_limits':{'query':2}}})['manipulation'].kind_limits['command'],1)

class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_readers_overlap_and_exclusive_writer_does_not(self):
        r=Resources();entered=asyncio.Event()
        async def write():
            async with r.acquire([Claim('db')],owner='writer',queue='memory',kind='write'):entered.set()
        async with r.acquire([Claim('db','shared')],owner='reader1',queue='memory',kind='query'):
            async with r.acquire([Claim('db','shared')],owner='reader2',queue='memory',kind='query'):
                self.assertEqual(r.held['db'],2)
                writer=asyncio.create_task(write());await until(lambda:bool(r.waiters))
                self.assertFalse(entered.is_set())
        await writer;self.assertTrue(entered.is_set());self.assertFalse(r.held);self.assertFalse(r.access)

    async def test_fifo_writer_is_not_starved_by_new_readers(self):
        r=Resources();order=[]
        async def job(mode,key,kind):
            async with r.acquire([Claim('db',mode)],owner=key,queue='memory',kind=kind):order.append(key)
        async with r.acquire([Claim('db','shared')],owner='first'):
            writer=asyncio.create_task(job('exclusive','writer','write'));await until(lambda:len(r.waiters)==1)
            reader=asyncio.create_task(job('shared','reader','query'));await until(lambda:len(r.waiters)==2)
            self.assertFalse(order)
        await asyncio.gather(writer,reader);self.assertEqual(order,['writer','reader'])

    async def test_exclusive_access_remains_exclusive_even_when_capacity_is_large(self):
        r=Resources(capacities={'camera':8})
        async with r.acquire([Claim('camera')],owner='control'):
            async def read():
                async with r.acquire([Claim('camera','shared')],owner='reader'):pass
            reader=asyncio.create_task(read());await until(lambda:bool(r.waiters))
            self.assertEqual(r.held,{'camera':1});reader.cancel();await asyncio.gather(reader,return_exceptions=True)

    async def test_fair_aging_blocks_new_readers_until_an_old_writer_can_run(self):
        r=Resources(policy='fair',aging_s=.01);order=[]
        async def writer():
            async with r.acquire([Claim('db')],owner='writer',queue='memory',kind='write'):order.append('writer')
        async def reader():
            async with r.acquire([Claim('db','shared')],owner='reader',queue='memory',kind='query'):order.append('reader')
        async with r.acquire([Claim('db','shared')],owner='initial'):
            w=asyncio.create_task(writer());await until(lambda:len(r.waiters)==1);await asyncio.sleep(.02)
            other=asyncio.create_task(reader());await until(lambda:len(r.waiters)==2)
            self.assertFalse(order)
        await asyncio.gather(w,other);self.assertEqual(order,['writer','reader'])

    async def test_weighted_capacity_is_atomic_and_impossible_requests_fail_immediately(self):
        r=Resources(capacities={'gpu':3})
        async with r.acquire([Claim('gpu','capacity',2)],owner='first'):
            async with r.acquire([Claim('gpu','capacity')],owner='second'):
                self.assertEqual(r.held['gpu'],3)
                async def wait():
                    async with r.acquire([Claim('gpu','capacity'),Claim('arm')],owner='third'):pass
                waiting=asyncio.create_task(wait());await until(lambda:bool(r.waiters))
                self.assertNotIn('arm',r.held);waiting.cancel();await asyncio.gather(waiting,return_exceptions=True)
        with self.assertRaises(AgenticError) as raised:
            async with r.acquire([Claim('gpu','capacity',4)]):pass
        self.assertEqual(raised.exception.code,'resource_capacity');self.assertFalse(r.waiters)

    async def test_shared_and_capacity_modes_cannot_bypass_each_other(self):
        r=Resources(capacities={'gpu':8})
        async with r.acquire([Claim('gpu','capacity')],owner='inference'):
            async def wrong_mode():
                async with r.acquire([Claim('gpu','shared')],owner='reader'):pass
            job=asyncio.create_task(wrong_mode());await until(lambda:bool(r.waiters))
            self.assertEqual(r.snapshot()['waiting'][0]['blocked_resources'],['gpu'])
            job.cancel();await asyncio.gather(job,return_exceptions=True)

    async def test_queries_and_commands_have_separate_kind_limits_and_shared_lane_limit(self):
        r=Resources()
        async with r.acquire([Claim('arm')],owner='first',queue='manipulation',kind='command'):
            async def command():
                async with r.acquire([Claim('other.arm')],owner='second',queue='manipulation',kind='command'):pass
            waiting=asyncio.create_task(command());await until(lambda:bool(r.waiters))
            async with r.acquire([],owner='query',queue='manipulation',kind='query'):
                q=r.admission.snapshot()['manipulation'];self.assertEqual(q['running'],2)
                self.assertEqual(q['kinds'],{'command':1,'query':1})
            self.assertNotIn('other.arm',r.held);waiting.cancel();await asyncio.gather(waiting,return_exceptions=True)

    async def test_unrelated_ready_query_is_not_blocked_by_resource_waiting_query(self):
        r=Resources()
        async with r.acquire([Claim('arm')],owner='moving'):
            async def feedback():
                async with r.acquire([Claim('arm')],owner='feedback',queue='manipulation',kind='query'):pass
            blocked=asyncio.create_task(feedback());await until(lambda:bool(r.waiters))
            async def status():
                async with r.acquire([],owner='status',queue='manipulation',kind='query'):pass
            await asyncio.wait_for(status(),.5)
            blocked.cancel();await asyncio.gather(blocked,return_exceptions=True)

    async def test_session_inflight_limit_covers_distinct_requests_and_other_sessions_continue(self):
        r=Resources(queues={'model':{'max_inflight':3,'per_session_inflight':1}})
        async with r.acquire([],owner='one',group='session-a',queue='model',kind='model'):
            async def same_session():
                async with r.acquire([],owner='two',group='session-a',queue='model',kind='model'):pass
            pending=asyncio.create_task(same_session());await until(lambda:bool(r.waiters))
            async with r.acquire([],owner='three',group='session-b',queue='model',kind='model'):
                self.assertEqual(r.admission.snapshot()['model']['sessions'],{'session-a':1,'session-b':1})
            pending.cancel();await asyncio.gather(pending,return_exceptions=True)
        self.assertFalse(r.admission.session_running);self.assertFalse(r.admission.kind_running)

    async def test_request_identity_is_uniform_and_metrics_do_not_claim_success(self):
        r=Resources()
        async with r.acquire([Claim('gpu')],owner='first',group='a',queue='model',kind='model'):
            async def waiting():
                async with r.acquire([Claim('gpu')],owner='model:request',group='b',queue='model',kind='model',source='client_model',key='request'):pass
            pending=asyncio.create_task(waiting());await until(lambda:bool(r.waiters))
            request=r.snapshot()['waiting'][0]['request']
            self.assertEqual(request['owner'],{'session_id':'b','acb_id':None,'source':'client_model'})
            json.dumps(request);pending.cancel();await asyncio.gather(pending,return_exceptions=True)
        stats=r.admission.snapshot()['model']['metrics']
        self.assertEqual(stats['admitted'],1);self.assertEqual(stats['completed'],1);self.assertEqual(stats['abandoned'],1)
        self.assertGreaterEqual(stats['run_s_total'],0)

    async def test_sdk_operation_records_acb_owner_profile_and_access(self):
        async def handler():return {'platform':'test','machine':'test','python':'3'}
        catalog=Catalog();catalog.register(builtin('system.info',(),handler))
        scheduler=Scheduler(catalog);scheduler.group_for=lambda _: 'session-a'
        key=scheduler.submit('acb-a','system.info',{});await scheduler.jobs[key]
        operation=scheduler.operations[key].to_dict()
        self.assertEqual(operation['owner'],{'session_id':'session-a','acb_id':'acb-a','source':'sdk'})
        self.assertEqual(operation['kind'],'query');self.assertEqual(operation['resource_claims'],[])
        self.assertEqual(operation['state'],'succeeded')
