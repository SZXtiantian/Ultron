"""A missed plate transit may authorize a single stationary aperture command."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import test_immediate_release as direct
from agentic.sdk.errors import AgenticError
from agentic.execution.acb.planning import execution_outcome


class MissedTransit(unittest.IsolatedAsyncioTestCase):
    opening = direct.ApertureAdmission.opening

    def setUp(self):
        move=direct.transport.CheckedTransport.move

        def measured(case,name):
            move(case,name,miss=.010646 if name=='transit' else 0.)

        with patch.object(direct.transport.CheckedTransport,'move',measured):
            direct.ApertureAdmission.setUp(self)
        self.assertTrue(self.t.state()['pose_unreached'])

    async def test_open_once_from_measured_pose_then_require_retreat_and_support(self):
        t=self.t
        measured=t.w.robot['tcp_position_m']
        opened=await self.opening()
        self.assertEqual(opened.state,'succeeded',opened.error)
        self.assertEqual(opened.result['release_scope'],'cleared')
        for x,y in zip(opened.result['plate_retreat']['position_m'][:2],measured[:2]):
            self.assertAlmostEqual(x,y)
        self.assertTrue(t.w.plate_receipt(t.owner,'item','plate')['open_confirmed'])
        self.assertIsNone(t.monitor())
        # The unit device only sends a receipt. Publish the corresponding
        # stationary end frame before asking SWS for the pending retreat.
        t.step+=1
        t.frame(opened.id,dict(position_m=measured,orientation_xyzw=t.w.robot['tcp_orientation_xyzw']))
        self.assertEqual(t.w.pending_plate_retreat(t.owner)['operation'],opened.id)
        self.assertNotIn(('item','supported_by','plate'),t.w.relations)
        again=await self.opening()
        self.assertEqual(again.state,'failed')
        self.assertEqual(len(self.calls),1)
        self.assertEqual(t.store.read(t.owner)['spent']['model_calls'],0)
        with self.assertRaises(AgenticError):t.move('clearance')
        t.plan['retreat']=opened.result['plate_retreat']
        t.move('retreat')
        self.assertIsNone(t.w.pending_plate_retreat(t.owner))

    async def test_insufficient_overlap_keeps_closed(self):
        result=await self.opening(False)
        self.assertEqual(result.error['code'],'pose_precondition')
        self.assertEqual(self.calls,[])
        self.assertEqual(self.t.monitor()['grip_operation_id'],'grip')

    async def test_missing_payload_keeps_closed_even_with_hold_pass(self):
        self.samples=None
        result=await self.opening()
        self.assertEqual(result.error['code'],'pose_precondition')
        self.assertEqual(self.calls,[])

    async def test_no_replay_of_transit_or_descent(self):
        for stage in ('transit','release'):
            with self.assertRaisesRegex(AgenticError,'No checked segment'):
                self.t.move(stage)

    async def test_nonplate_requires_checked_reached_release(self):
        with self.t.store.transaction() as db:
            db.execute("""UPDATE native_operations SET body=json_remove(body,
                '$.result.operation_plan.plate_destination') WHERE id='plan'""")
        result=await self.opening()
        self.assertEqual(result.error['code'],'pose_precondition')
        self.assertEqual(self.calls,[])

    async def test_permission_scope_and_atomic_consumption(self):
        t=self.t
        op=NS(task_id=t.owner,id='open',owner={})
        params=dict(opening=1.)
        sample=patch.object(t.w,'_payload_input',return_value=self.samples)
        mock=AsyncMock(return_value=dict(status='PASS',plate_check=dict(area_ok=True,overlap=.8)))
        with sample,patch('agentic.kernel.services.physical_evidence.cpu_geometry',mock):
            await t.w.check_plate_open(op,t.monitor())
            auth=t.monitor()['plate_open']
            self.assertEqual(auth['missed_transport']['motion'],'transit')
            for obj,field,bad in (
                    (vars(op),'task_id','other'),(vars(op),'id','other'),
                    (t.w.robot,'artifact_id','older'),(auth,'episode_id','old-scene'),
                    (auth,'grip_operation_id','wrong'),(auth,'destination_handle','old-plate'),
                    (auth['plate_check'],'overlap',.7999),(t.monitor(),'status','UNKNOWN')):
                with self.subTest(field=field),patch.dict(obj,{field:bad}):
                    with self.assertRaises(AgenticError):
                        t.e.before(op,t.gripper,params)
            t.e.before(op,t.gripper,params)
            with self.assertRaises(AgenticError):t.e.before(op,t.gripper,params)

    def decide(self,status,reason,check):
        t=self.t
        row=dict(acb_id=t.owner,original_goal='transfer')
        transit=next(o for o in t.k.acbs.agent.history(t.owner) if o['id']=='transit')
        self.assertIsNone(execution_outcome(row,t.w,[transit]))
        place=dict(id='placement',state='succeeded',capability='placement.plan',
                   params=dict(before=t.w.robot['artifact_id'],instance_id='item',destination_id='plate'),
                   result=dict(status=status,reason=reason,plate_check=check))
        return execution_outcome(row,t.w,[place]),row['grasp_recovery']

    def test_plate_open_clears_missed_motion_blocker_on_revision(self):
        error,book=self.decide('PASS','plate_open',dict(area_ok=True,overlap=.8))
        self.assertIsNone(error)
        self.assertNotIn('execution_block',book)
        with self.assertRaises(AgenticError):self.t.aperture('unchecked',1.,1.)

    def test_no_checked_alternative_ends_without_retry(self):
        for reason in ('outside_release_area','no_confirmed_payload_surface'):
            error,_=self.decide('UNKNOWN',reason,dict(area_ok=False,overlap=.79))
            self.assertEqual(error['code'],'no_checked_remaining_route')
            self.assertEqual(error['reason'],reason)
            self.assertEqual(error['grip_operation_id'],'grip')
            self.assertEqual(self.calls,[])

    async def test_missing_or_mismatched_motion_receipt(self):
        t=self.t
        history=t.k.acbs.agent.history(t.owner)
        receipt=next(o['result'] for o in history if o['id']=='transit')
        for field,value in [('command_completed',False),('target_reached',True),
                            ('target_position_m',t.plan['inspection']['position_m']),
                            ('position_m',t.plan['transit']['position_m'])]:
            with self.subTest(field=field),patch.dict(receipt,{field:value}):
                self.assertIsNone(t.w.missed_plate_transport(t.monitor(),history))
