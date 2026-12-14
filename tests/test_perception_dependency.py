"""Admission tests use the scheduler and the same SWS commit path as streaming."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import test_unknown_transport as checked
from agentic.execution.acb.planning import execution_outcome
from agentic.kernel.catalog import Capability
from agentic.kernel.permissions import Permissions


class PerceptionDependency(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        robot=checked.CheckedTransport()
        robot.setUp()
        self.addCleanup(robot.doCleanups)
        self.r=robot
        robot.move('inspection')
        robot.verify('PASS')
        self.k=robot.k
        self.w=robot.w
        self.key=robot.owner
        self.store=robot.store
        self.lease=self.store.acquire(self.key,'runner',100)
        self.owner=self.k.acbs.agent.owner(self.store.read(self.key),'dag_node','transfer','transfer')
        self.w.latest_perception_step-=1
        self.calls=[]
        async def invoke(**params):
            self.calls.append(params)
            return dict(params,command_completed=True,target_reached=True)
        cap=Capability('test.carry','device',('robot.arm',),invoke,dict,
                       queue='manipulation',kind='command',metadata=robot.motion.metadata)
        self.k.catalog.register(cap)
        self.scheduler=self.k.scheduler
        self.scheduler.permissions=Permissions(True,False)
        self.addAsyncCleanup(self.scheduler.shutdown)

    def start(self):
        self.oid=self.scheduler.submit(self.key,'test.carry',self.r.plan['clearance'],
                                       source_node='transfer',owner=self.owner,timeout=30)
        return self.scheduler.operations[self.oid]

    async def wait_suspend(self):
        for _ in range(50):
            await asyncio.sleep(0)
            if self.w.subscriptions:return
        self.fail(self.scheduler.operations[self.oid].error)

    def accept(self):
        self.w.accept(NS(id='real-stream-operation',state='succeeded',queue_wait_s=.1,
            finished_at=time.time(),result=dict(step=self.r.step,session_id='stream',tracks=[],
                episode_id='scene',status='PASS')))

    def journal(self):
        with self.store.connection() as db:
            return [(k,json.loads(p)) for k,p in db.execute(
                "SELECT kind,payload FROM events WHERE parent=? AND kind LIKE 'perception.%' ORDER BY seq",(self.key,))]

    async def done(self):
        await asyncio.wait_for(self.scheduler.events[self.oid].wait(),1)
        self.assertFalse(self.w.subscriptions)
        self.assertEqual(self.store.read(self.key)['spent']['model_calls'],0)
        return self.scheduler.operations[self.oid]

    async def test_resume_at_31_33_without_another_call(self):
        clock=NS(time=time.time,monotonic=lambda:clock.now,now=0.)
        with patch('agentic.kernel.effects.time',clock):
            op=self.start()
            await self.wait_suspend()
            clock.now=30.
            await asyncio.sleep(0)
            self.assertIsNone(op.started_at)
            self.assertEqual(op.waiting_reason,'perception_pending')
            clock.now=31.33
            self.accept()
            self.assertEqual((await self.done()).state,'succeeded')
            self.assertEqual(len(self.calls),1)
            self.assertEqual(list(self.scheduler.operations),[op.id])
            self.assertEqual([k for k,_ in self.journal()],
                             ['perception.suspended','perception.resumed','perception.consumed'])
            self.assertAlmostEqual(self.journal()[-1][1]['elapsed_s'],31.33)

    async def test_observation_before_call(self):
        self.accept()
        self.start()
        self.assertEqual((await self.done()).state,'succeeded')
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.journal()[0][1]['waited'])

    async def test_commit_between_check_and_subscription(self):
        subscribe=self.w.subscribe
        def race(*args):
            self.accept()
            return subscribe(*args)
        with patch.object(self.w,'subscribe',race):
            self.start()
            self.assertEqual((await self.done()).state,'succeeded')
        self.assertEqual(len(self.calls),1)

    async def test_duplicate_and_unrelated(self):
        self.start()
        await self.wait_suspend()
        for target,step in [('foreign',self.r.step),('item',self.r.step-1)]:
            self.w.emit('retention.updated',owner=self.key,step=step,grip='grip',target=target)
            await asyncio.sleep(0)
        self.assertFalse(self.calls)
        self.accept()
        self.w.emit('retention.updated',owner=self.key,step=self.r.step,grip='grip',target='item')
        self.assertEqual((await self.done()).state,'succeeded')
        self.assertEqual(len(self.calls),1)

    async def test_no_response_finite_exit(self):
        self.k.config.kernel['perception_wait_s']=.025
        self.start()
        op=await self.done()
        self.assertEqual(op.error['code'],'perception_blocked')
        self.assertEqual(op.error['details']['reason'],'perception_timeout')
        self.assertFalse(self.calls)
        self.assertIsNone(op.started_at)
        self.assertEqual(self.journal()[-1][0],'perception.blocked')

    async def test_failure_during_wait_uses_existing_recovery(self):
        self.start()
        await self.wait_suspend()
        self.r.verify('FAIL')
        op=await self.done()
        self.assertEqual(op.error['code'],'precondition_failed')
        self.assertEqual(self.store.read(self.key)['grasp_recovery']['active']['grip'],'grip')
        self.assertFalse(self.calls)

    async def test_revalidate_segment_at_dispatch(self):
        self.start()
        await self.wait_suspend()
        self.w.robot['tcp_position_m']=[.6,.6,.6]
        self.accept()
        self.assertEqual((await self.done()).error['code'],'pose_precondition')
        self.assertFalse(self.calls)

    async def test_cancel_drops_subscription(self):
        self.start()
        await self.wait_suspend()
        self.scheduler.jobs[self.oid].cancel()
        self.assertEqual((await self.done()).state,'cancelled')
        self.assertFalse(self.calls)

    def test_two_decisions_and_revisions(self):
        for revision in (1,2):
            with self.store.edit(self.key) as (_,row):
                row.update(policy_revision=revision,graph_revision=revision)
                op=dict(capability='robot.move_tip',id=str(revision),state='failed',
                        error=dict(code='pose_precondition',message='different words '+str(revision)))
                outcome=execution_outcome(row,self.w,[op])
                if revision==1:self.assertIsNone(outcome)
                else:self.assertEqual(outcome['code'],'execution_no_progress')
        record=self.store.read(self.key)
        self.assertEqual(record['decision_outcomes'][-1],record['decision_outcomes'][-2])

    def test_no_progress_on_repeated_observation(self):
        row=self.store.read(self.key)
        blocked=dict(id='1',capability='placement.plan',state='succeeded',
                     result=dict(status='UNKNOWN',reason='missing_current_measurement'))
        self.assertIsNone(execution_outcome(row,self.w,[blocked]))
        read=dict(id='2',capability='robot.snapshot',state='succeeded',result=dict(artifact_id='new'))
        self.assertEqual(execution_outcome(row,self.w,[read])['code'],'execution_no_progress')

    def test_successful_rebinding_is_progress(self):
        row=self.store.read(self.key)
        first=dict(id='1',capability='evidence.bind_targets',state='timed_out',error=dict(code='timeout'))
        second=dict(id='2',capability='evidence.bind_targets',state='succeeded',
                    result=dict(bindings=[dict(name='part',state='BOUND')]))
        self.assertIsNone(execution_outcome(row,self.w,[first]))
        self.assertIsNone(execution_outcome(row,self.w,[second]))
        self.assertNotIn('execution_block',row['grasp_recovery'])

    def test_unrelated_read_cannot_clear_motion_refusal(self):
        row=self.store.read(self.key)
        op=dict(id='1',capability='robot.move_tip',state='failed',error=dict(code='pose_precondition'))
        execution_outcome(row,self.w,[op])
        other=dict(id='2',capability='perception.locate',state='succeeded',
                   result=dict(status='PASS',object_id='another'))
        noop=dict(id='3',capability='robot.move_tip',state='succeeded',
                  result=dict(command_completed=True,target_reached=True,reused=True))
        self.assertEqual(execution_outcome(row,self.w,[other,noop])['code'],'execution_no_progress')

    def test_hard_wait_timeout_terminates_without_replanning(self):
        row=self.store.read(self.key)
        op=dict(id='1',capability='robot.move_tip',state='failed',
                error=dict(code='perception_blocked',message='perception_timeout'))
        self.assertEqual(execution_outcome(row,self.w,[op])['code'],'perception_blocked')

    def test_checked_motion_clears_block(self):
        row=self.store.read(self.key)
        op=dict(id='1',capability='robot.move_tip',state='failed',error=dict(code='pose_precondition'))
        execution_outcome(row,self.w,[op])
        self.w.robot['tcp_position_m']=[.1,0.,.1]
        moved=dict(id='2',capability='robot.move_tip',state='succeeded',
                   result=dict(command_completed=True,target_reached=True))
        self.assertIsNone(execution_outcome(row,self.w,[moved]))
        self.assertNotIn('execution_block',row['grasp_recovery'])
