"""Kernel accounting and native retry Policy regression. No device/model access."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from agentic.execution.acb.planning import PlanningAgent, recovery_outcome, retry_policy
from agentic.execution.acb.store import ControlStore
from agentic.execution.native_ir import compile_graph
from agentic.kernel.services.physical_evidence import (
    accepted_feedback, recovery_book, recovery_limit, reserve_grasp, reserve_recovery_model,
    recovery_feedback, register_failure, same_contact)
from agentic.kernel.taskgraph import TaskGraph
from agentic.sdk.errors import AgenticError


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.row=dict(acb_id='a',deadline=time.time()+600)
        self.book=recovery_book(self.row,'episode')
        self.point=dict(position_m=[0.,0.,.01],candidate_id='one')
        self.active=dict(stage='plan',grip='old',target='a',ref='ref',since=time.time())
        self.store=Mock()

    def test_no_fourth_physical_close(self):
        for i in range(3):
            reserve_grasp(self.book,'a',str(i),self.point,'op')
        with self.assertRaisesRegex(AgenticError,'fourth'):
            reserve_grasp(self.book,'a','four',self.point,'op')
        self.assertEqual(self.book['attempts']['a'],['0','1','2'])

    def test_reservation_is_idempotent_on_resend(self):
        reserve_grasp(self.book,'a','old',self.point,'op')
        with self.assertRaises(AgenticError):reserve_grasp(self.book,'a','old',self.point,'op')
        self.assertEqual(self.book['attempts']['a'],['old'])

    def test_completed_and_failed_contacts(self):
        self.book['completed']['b']={'operation':'placed'}
        self.book['failures']['old']=dict(contact=self.point,target='a')
        with self.assertRaises(AgenticError):reserve_grasp(self.book,'b','x',self.point,'op')
        other=dict(self.point,candidate_id='another',position_m=[.0001,0.,.01])
        with self.assertRaises(AgenticError):reserve_grasp(self.book,'a','y',other,'op')
        other['position_m']=[.02,0.,.01]
        self.assertFalse(same_contact(self.point,other))
        reserve_grasp(self.book,'a','y',other,'op')

    def test_two_stalled_decisions_ignore_policy_and_artifact(self):
        self.book['active']=self.active
        for n in range(3):
            self.row.update(graph_revision=n,artifact_id=str(n))
            recovery_outcome(self.row,'reset:old')
        self.assertEqual(recovery_limit(self.book,'a'),'recovery_no_progress')

    def reserve(self):
        return reserve_recovery_model(self.store,None,self.row,'episode','op','planning')

    def test_target_limit_failed_calls_stay_charged(self):
        self.book['active']=self.active
        for _ in range(4):self.assertEqual(self.reserve(),60)
        with self.assertRaises(AgenticError):self.reserve()
        self.assertEqual(self.book['calls'],4)
        self.assertEqual(recovery_limit(self.book,'a'),'target_recovery_models_exhausted')

    def test_episode_limit_over_different_plans(self):
        self.book['active']=self.active
        for i in range(6):
            self.active.update(target=str(i),plan=str(i))
            self.reserve()
        self.assertEqual(recovery_limit(self.book,'new'),'episode_recovery_models_exhausted')
        with self.assertRaises(AgenticError):self.reserve()

    def test_time_includes_previous_resets_and_waits(self):
        self.book.update(active=self.active,elapsed=155.)
        self.assertLessEqual(self.reserve(),25.)
        self.active['since']-=26.
        self.assertEqual(recovery_limit(self.book,'a'),'recovery_time_exhausted')
        with self.assertRaises(AgenticError):self.reserve()

    def test_no_model_during_reset(self):
        self.book['active']=dict(self.active,stage='resetting')
        with self.assertRaises(AgenticError):self.reserve()
        self.assertEqual(self.book['calls'],0)

    def test_unaccepted_foreign_and_stale(self):
        world=Mock(episode='episode',_ended=False,_grip_fence={'owner':'grip'},
                   bindings={'grip':dict(owner_acb='owner')})
        world.retention.return_value=dict(status='FAIL',monitor_status='LOST',evidence_refs=['ref'])
        world.kernel.effects.grip_operation.return_value='grip'
        event=dict(kernel_accepted=True,episode_id='episode',owner_acb_id='owner',
                   evidence_refs=['ref'],grip_operation_id='grip')
        for change in [dict(kernel_accepted=False),dict(episode_id='prior'),
                       dict(grip_operation_id='stale'),dict(owner_acb_id='other')]:
            self.assertIsNone(register_failure(world,'owner','grip',event=dict(event,**change)))
        world.store.edit.assert_not_called()

    def test_require_fresh_verified_reset(self):
        failure=dict(owner='a',episode='episode',ref='ref',accepted_at=time.time())
        self.book['failures']['old']=failure
        self.assertFalse(accepted_feedback(self.row,'other'))
        self.assertFalse(accepted_feedback(dict(self.row,acb_id='b'),'episode'))
        for t in [time.time()-1,time.time()+1]:
            self.assertEqual(recovery_feedback([],'ref','obj',t,accepted=[failure])['status'],'UNKNOWN')

    def test_acb_reload_keeps_counters_and_claim(self):
        with tempfile.TemporaryDirectory() as d:
            store=ControlStore(Path(d))
            key=store.create('session','request','move',[],{})['acb_id']
            with store.edit(key) as (_,row):
                book=recovery_book(row,'episode')
                reserve_grasp(book,'a','close',self.point,'plan')
                book['active']=dict(self.active,stage='resetting')
                book['calls']=2
            row=ControlStore(Path(d)).read(key)
            row.update(graph_revision=20,agent_epoch=50)
            self.assertEqual(recovery_book(row,'episode'),book)
            self.assertEqual(recovery_book(row,'fresh')['calls'],0)

    def test_already_consumed_grip_cannot_be_reused(self):
        self.book['active']=dict(self.active,stage='retry',plan='replacement')
        reserve_grasp(self.book,'a','close2',self.point,'replacement')
        with self.assertRaises(AgenticError):
            reserve_grasp(self.book,'a','close3',self.point,'replacement')


class RecoveryFlowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store=ControlStore(Path(d.name))
        self.key=self.store.create('s','q','recover',[],{})['acb_id']
        self.lease=self.store.acquire(self.key,'owner',90)
        self.agent=PlanningAgent(SimpleNamespace(store=self.store,
            kernel=SimpleNamespace(world=SimpleNamespace(episode='ep',bindings={'new':{}}),graphs={},
                                   effects=SimpleNamespace(grip_operation=lambda *_:None))))
        with self.store.edit(self.key) as (_,row):
            book=recovery_book(row,'ep')
            book['active']=dict(grip='grip',ref='ref',target='a',since=time.time(),stage='reset',visited=[])
            book['failures']['grip']=dict(target='a',contact=dict(position_m=[0.,0.,0.]),destination='dst')
            book['attempts']['a']=['grip']

    async def advance(self):
        await self.agent._recover(self.store.read(self.key),self.lease)
        return self.store.read(self.key)

    async def test_unsafe_reset_terminal(self):
        self.agent._local_reset=AsyncMock(side_effect=AgenticError('unsafe_reset','occupied'))
        row=await self.advance()
        self.assertEqual((row['status'],row['error']['code']),('FAILED','unsafe_reset'))

    async def test_claim_remeasure_new_contact_and_verify(self):
        self.agent._local_reset=AsyncMock(return_value='frame')
        row=await self.advance()
        self.assertTrue(row['grasp_recovery']['failures']['grip']['claimed'])
        p=dict(position_m=[.02,.01,.2],orientation_xyzw=[0.,0.,0.,1.],speed_scale=1.)
        choice=dict(p,candidate_id='new')
        plan=dict(operation_plan=dict(trajectory_check='sampled_urdf_depth',candidate_id='new',
            approach=p,contact=p,inspection=p,close_steps=3),candidates=[choice],status='PASS',recovery_operation='ref')
        history=[]
        async def replace(row,owner,name,params):
            self.assertEqual(name,'grasp.plan')
            self.assertEqual(params,dict(object_id='a',destination_object_id='dst',recovery_from='ref',before='frame'))
            history.append(dict(id='new',owner=owner,result=plan,capability=name))
            return plan
        self.agent.call=replace
        self.agent.history=lambda key:history
        row=await self.advance()
        self.assertEqual(row['grasp_recovery']['active']['stage'],'retry')
        async def execute(row,lease,decision):
            self.assertIn('sdk.robot.set_gripper',decision['source'])
            with self.store.edit(self.key) as (_,live):
                reserve_grasp(live['grasp_recovery'],'a','grip2',choice,'new')
            history.append(dict(id='check',state='succeeded',capability='evidence.verify',
                result=dict(status='PASS',effect='payload_held',active_references=dict(grip_operation_id='grip2'),
                            grip_context={'lift':.04})))
        self.agent.execute=execute
        row=await self.advance()
        self.assertEqual(row['status'],'RUNNING')
        self.assertIsNone(row['grasp_recovery']['active'])
        self.assertEqual(row['grasp_recovery']['attempts']['a'],['grip','grip2'])
        self.agent._local_reset.assert_awaited_once()

    async def test_pending_observations_cannot_spin(self):
        self.agent._local_reset=AsyncMock(return_value='frame')
        await self.advance()
        self.agent.call=AsyncMock(return_value=dict(status='UNKNOWN',reason='perception_pending'))
        self.agent.history=lambda key:[dict(owner=self.agent.call.await_args.args[1],id='planning')]
        await self.advance()
        await self.advance()
        row=await self.advance()
        self.assertEqual(self.agent.call.await_count,2)
        self.assertEqual(row['error']['code'],'recovery_no_progress')
        self.assertEqual(row['status'],'FAILED')


class RetryPolicyTest(unittest.IsolatedAsyncioTestCase):
    async def run_policy(self,miss=None):
        pose=dict(position_m=[.2,.1,.03],orientation_xyzw=[0.,1.,0.,0.],speed_scale=1.)
        plan=dict(approach=pose,contact=pose,inspection=pose,approach_via=pose,close_steps=3)
        catalog=[dict(name=n) for n in ('robot.move_tip','robot.set_gripper','robot.snapshot','evidence.verify')]
        graph=TaskGraph(compile_graph(retry_policy(plan,'abc'),catalog))
        calls=[]
        async def dispatch(key,node,params):
            name=node['capability_id']
            calls.append(name)
            if name=='evidence.verify':return dict(status='UNKNOWN')
            return dict(command_completed=True,target_reached=(len(calls)!=miss))
        await graph.run(dispatch,lambda graph:None)
        return calls

    async def test_stop_short_of_contact(self):
        self.assertEqual(await self.run_policy(3),['robot.move_tip']*3)

    async def test_real_revision_order_and_inspection_miss(self):
        self.assertEqual(await self.run_policy(7),['robot.move_tip']*3+['robot.snapshot',
            'robot.set_gripper','robot.snapshot','robot.move_tip','evidence.verify'])
