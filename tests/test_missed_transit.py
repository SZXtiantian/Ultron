"""A missed plate transit may authorize a single stationary aperture command."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import test_immediate_release as direct
from agentic.sdk.errors import AgenticError
from agentic.execution.acb.planning import execution_outcome
from agentic.execution.native_ir import compile_graph
from agentic.kernel.identity import identity
from agentic.kernel.taskgraph import TaskGraph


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

    async def settled_retreat(self, **changes):
        t=self.t
        opened=await self.opening()
        t.step+=1
        t.frame(opened.id,dict(position_m=t.w.robot['tcp_position_m'],
                               orientation_xyzw=t.w.robot['tcp_orientation_xyzw']))
        target=opened.result['plate_retreat']
        t.k.config.vision['kinematics_urdf']='offline'
        op=NS(task_id=t.owner,id='retreat',owner={})
        with patch('agentic.kernel.services.physical_evidence.cpu_geometry',
                   AsyncMock(return_value=dict(status='PASS'))) as check:
            await t.e.wait_for_retention(op,t.motion,10.)
            check.assert_awaited_once()
        t.e.before(op,t.motion,target)
        actual=list(target['position_m'])
        actual[2]-=.005378
        result=dict(simulated=True,frame_id='base',target_position_m=target['position_m'],
                    position_m=actual,orientation_xyzw=target['orientation_xyzw'],steps_used=9,
                    command_completed=True,target_reached=False,rotation_error_rad=.012,
                    translation_error_m=.005378,termination_reason='settle_ended')
        result.update(changes)
        t.step+=1
        t.frame(op.id,result)
        t.e.after(op,t.motion,target,result)
        direct.CONTRACTS['robot.move_tip'].output(result)
        return opened,result

    async def test_settled_plate_retreat_can_observe_without_faking_arrival(self):
        opened,result=await self.settled_retreat()
        t=self.t
        self.assertEqual(result['plate_retreat_of'],opened.id)
        self.assertFalse(result['target_reached'])
        self.assertTrue(t.state()['pose_unreached'])
        with self.assertRaises(AgenticError):
            t.aperture('close-again',0.,0.)
        row=dict(acb_id=t.owner,original_goal='transfer')
        execution_outcome(row,t.w,[dict(id='retreat',capability='robot.move_tip',
                                        state='succeeded',result=result)])
        self.assertNotIn('execution_block',row['grasp_recovery'])

        # Pass the actual retreat receipt through Discovery. The geometry
        # verdict still decides whether the object stayed on the plate.
        t.record('retreat','robot.move_tip',result)
        photo=t.w.robot['artifact_id']
        history=t.k.acbs.agent.history(t.owner)
        history.append(dict(id='photo',kind='artifact',capability='robot.snapshot',
                            state='succeeded',started_at=opened.finished_at+10,
                            result=dict(artifact_id=photo,image_available=True)))
        for op in history:op.setdefault('owner',{})
        self.s.operations['support']=NS(id='support',task_id=t.owner,owner=self.owner)
        token=identity.set({'operation_id':'support'})
        try:
            with patch.object(t.k.acbs.agent,'history',return_value=history), \
                 patch.object(t.k.acbs.agent,'call',new_callable=AsyncMock) as geometry:
                for status in ('FAIL','PASS'):
                    geometry.return_value=dict(status=status,reason='measured',plate_separated=True)
                    verdict=await t.k.discovery.verify(artifact_id=photo,effect='supported_by',
                        object_id='item',destination_object_id='plate',methods=['geometry'])
                    self.assertEqual(verdict['status'],status,verdict)
                result['plate_retreat_of']='0'*32
                history[-2]['result']=result
                verdict=await t.k.discovery.verify(artifact_id=photo,effect='supported_by',
                    object_id='item',destination_object_id='plate',methods=['geometry'])
                self.assertEqual(verdict['reason'],'awaiting_measured_plate_retreat')
                self.assertEqual(geometry.await_count,2)
        finally:
            identity.reset(token)
            self.s.operations.pop('support')

    async def test_no_soft_miss_on_step_limit(self):
        _,result=await self.settled_retreat(termination_reason='step_limit',plate_retreat_of='0'*32)
        self.assertNotIn('plate_retreat_of',result)

    async def test_handled_carry_miss_does_not_block_next_pickup(self):
        opened,retreat=await self.settled_retreat()
        source="""async def main(sdk, apps):
    moved = await sdk.robot.move_tip(position_m=[0.25,0.,0.10])
    if not moved["target_reached"]:
        opened = await sdk.robot.set_gripper(opening=1.)
        await sdk.robot.move_tip(position_m=opened["plate_retreat"]["position_m"])
        result = await sdk.evidence.verify(effect="supported_by", object_id="item", destination_object_id="plate")
        if result["status"] != "PASS":
            return "blocked"
    return await sdk.robot.move_tip(position_m=[0.1,0.,0.1])
"""
        catalog=[dict(name='robot.move_tip',**self.t.motion.metadata),
                 dict(name='robot.set_gripper',**self.t.gripper.metadata),dict(name='evidence.verify')]
        graph=TaskGraph(compile_graph(source,catalog))
        replies=iter([dict(command_completed=True,target_reached=False),opened.result,retreat,
                      dict(status='PASS'),dict(target_reached=True)])
        async def dispatch(*args):return next(replies)
        result=await graph.run(dispatch,lambda _:None)
        self.assertEqual(graph.errors,{})
        self.assertEqual(result,dict(target_reached=True))

    async def test_only_checked_retreat_continues_to_support_and_next_plan(self):
        _,result=await self.settled_retreat()
        catalog=[dict(name='robot.move_tip',**self.t.motion.metadata),
                 dict(name='evidence.verify'),dict(name='grasp.plan')]
        source="""async def main(sdk, apps):
    await sdk.robot.move_tip(position_m=[0.25,0.,0.12])
    s = await sdk.evidence.verify(effect="supported_by", object_id="item", destination_object_id="plate")
    if s["status"] != "PASS":
        return "unconfirmed"
    return await sdk.grasp.plan(object_id="next", destination_object_id="plate")
"""
        for tag,status,expected in ((True,'PASS',3),(True,'UNKNOWN',2),(True,'FAIL',2),(False,'PASS',1)):
            graph=TaskGraph(compile_graph(source,catalog))
            seen=[]
            async def dispatch(key,node,params):
                seen.append(node['capability_id'])
                if len(seen)==1:
                    receipt=result.copy()
                    if not tag:receipt.pop('plate_retreat_of')
                    return receipt
                return dict(status=status)
            await graph.run(dispatch,lambda _:None)
            self.assertEqual(seen,[c['name'] for c in catalog][:expected])
            if not tag:self.assertEqual(next(iter(graph.errors.values()))['code'],'effect_unconfirmed')

    def test_occluded_miss_requires_same_motion_and_stable_grip(self):
        t=self.t
        rel=t.monitor()
        rel.update(status='UNKNOWN',monitor_status='OCCLUDED',
                 last_positive_step=t.step-1,payload=None,plate_projection=None)
        history=t.k.acbs.agent.history(t.owner)
        frames=t.w.frames
        frames[t.step-1]=dict(t.w.robot,step=t.step-1,gripper_opening=.4)
        frames[rel['close_step']]['gripper_opening']=.4
        t.w.robot['gripper_opening']=.4
        def check():
            with patch.object(t.k.catalog,'get',return_value=t.motion):
                return t.w._registered_transit(rel,history)
        self.assertEqual(check()['position'],t.w.robot['tcp_position_m'])
        t.w.robot['gripper_opening']=0.
        self.assertIsNone(check())
        t.w.robot['gripper_opening']=.4
        frames[t.step-1]['operation_id']='other'
        self.assertIsNone(check())

    def test_switched_label_requires_distinct_preexisting_body_and_live_depth_check(self):
        t=self.t
        rel=t.monitor()
        rel.update(status='UNKNOWN',monitor_status='SUSPECTED_LOSS',reason='separated_cloud',
                   last_positive_step=t.step-1,payload=None,plate_projection=None)
        history=t.k.acbs.agent.history(t.owner)
        frames=t.w.frames
        frames[t.step-1]=dict(t.w.robot,step=t.step-1,gripper_opening=.4)
        frames[rel['close_step']]['gripper_opening']=.4
        t.w.robot['gripper_opening']=.4
        earlier=dict(center_m=[.1,-.3,.01],raw_object_id='a',extent_m=[.09,.04,.04])
        def check(current):
            with patch.object(t.k.catalog,'get',return_value=t.motion),patch.object(t.w,'measurement',side_effect=[current,earlier]):
                return t.w._registered_transit(rel,history)
        self.assertIsNone(check(None))
        self.assertIsNone(check(dict(earlier,raw_object_id='b')))
        self.assertIsNone(check(dict(earlier,center_m=[.1,.3,.01])))
        self.assertIn('contact',check(earlier))
        self.assertNotIn('plate_open',rel)
        rel['initial_verification_id']='verified'
        jump=dict(earlier,instance_id='current',observation_id=t.w.robot['artifact_id'],
                  center_m=[.1,.3,.12],extent_m=[.08,.002,.24])
        with patch.object(t.w.kernel,'config',NS(vision={'kinematics_urdf':'robot'})):
            self.assertIsNone(check(dict(jump,observation_id='old')))
            self.assertIsNone(check(dict(jump,raw_object_id='neighbour')))
            self.assertEqual(check(jump)['suspect_instance'],'current')
            self.assertNotIn('plate_open',rel)
            t.w.robot['gripper_opening']=0.
            self.assertIsNone(check(jump))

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
