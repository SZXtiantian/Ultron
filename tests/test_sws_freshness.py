"""Causal device-step coalescing and bounded candidate refresh."""
import asyncio
import json
import math
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch

import test_unknown_transport as checked
from agentic.execution.acb.planning import execution_outcome
from agentic.sdk.errors import AgenticError


class SWSFreshness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.r=checked.CheckedTransport()
        self.r.setUp()
        self.addCleanup(self.r.doCleanups)
        self.w=self.r.w
        self.k=self.r.k
        self.key=self.r.owner
        self.store=self.r.store
        self.lease=self.store.acquire(self.key,'runner',100)
        self.row=self.store.read(self.key)
        self.owner=self.k.acbs.agent.owner(self.row,'dag_node','contact','contact')
        self.w.add_categories(['part'])
        self.addAsyncCleanup(self.k.scheduler.shutdown)

    def expose(self,n,op='motion'):
        for i in range(self.w.latest_device_step+1,n+1):
            f=dict(self.w.robot,step=i,timestamp=time.time()-.8,artifact_id='sensor'+str(i),operation_id=op)
            self.w.frames[i]=f
            self.w.commit(i,[('robot',None,f)])
            self.w.latest_device_step=i

    def commit_sample(self,n,tracks=None):
        self.w.accept(NS(id='stream'+str(n),state='succeeded',error=None,queue_wait_s=.12,
            created_at=time.time()-.5,started_at=time.time()-.3,finished_at=time.time()-.1,
            result=dict(status='PASS',episode_id='scene',session_id='stream',step=n,tracks=tracks or [])))

    async def test_latest_after_gpu_queue_and_one_request(self):
        self.expose(4)
        request=AsyncMock()
        self.expose(9)
        with patch.object(self.w.worker,'request',request):
            await self.w.infer(episode_id='scene',step=4,artifact_id='sensor4')
        args=request.await_args.args[1]
        self.assertEqual((args['step'],args['previous_step'],args['artifact_id']),(9,2,'sensor9'))
        self.commit_sample(9)
        self.assertIsNone(self.w._next_frame())
        with self.store.connection() as db:
            v,committed=db.execute("SELECT state_after,timestamp FROM world_history WHERE entity='stream' AND control_step=9").fetchone()
        v=json.loads(v)
        self.assertEqual(v['coalesced'],6)
        self.assertLess(v['captured_at'],v['started_at'])
        self.assertLess(v['finished_at'],committed)

    async def test_demand_coalescing_and_protected_order(self):
        self.expose(12)
        self.w.demand(7,'grasp.plan')
        self.w.demand(7,'perception.locate')
        self.w._evidence_steps.update((5,8,9,10))
        seen=[]
        while self.w._next_frame() is not None:
            step=self.w._next_frame()
            seen.append(step)
            self.w._inflight=('scene',step,self.w.latest_perception_step)
            self.commit_sample(step)
        self.assertEqual(seen,[5,7,8,9,10,12])
        self.assertFalse(self.w._demands)

    async def test_new_camera_before_commit_and_shared_waiters(self):
        self.expose(6)
        waits=[asyncio.create_task(self.w.require_current(self.row,n)) for n in ('grasp.plan','perception.locate')]
        await asyncio.sleep(0)
        self.assertEqual(len(self.w._demands[6]),2)
        self.w._inflight=('scene',6,2)
        self.commit_sample(6)
        self.assertEqual([x['step'] for x in await asyncio.gather(*waits)],[6,6])
        self.assertEqual(self.store.read(self.key)['spent']['model_calls'],0)

    async def test_support_waits_for_current_instances_before_dispatch(self):
        self.expose(6)
        agent=self.k.acbs.agent
        with (patch.object(self.k.scheduler,'submit',return_value='verify') as submit,
              patch.object(agent,'wait_op',AsyncMock(return_value={'status':'PASS'}))):
            request=asyncio.create_task(agent.call(self.row,self.owner,'evidence.verify',
                dict(effect='supported_by',artifact_id=self.w.robot['artifact_id'])))
            await asyncio.sleep(0)
            submit.assert_not_called()
            self.assertIn(6,self.w._demands)
            self.w._inflight=('scene',6,2)
            self.commit_sample(6)
            self.assertEqual(await request,{'status':'PASS'})
            submit.assert_called_once()

    async def test_new_exposure_invalidates_reader(self):
        self.expose(3)
        task=asyncio.create_task(self.w.require_current(self.row,'grasp.plan'))
        await asyncio.sleep(0)
        self.expose(4)
        self.commit_sample(3)
        with self.assertRaisesRegex(AgenticError,'scene_changed'):
            await task

    async def test_late_commit_historical_only(self):
        self.expose(4)
        self.w._inflight=('scene',4,2)
        self.commit_sample(4)
        old=dict(self.w.objects)
        self.commit_sample(3,[dict(track_id=1,category='foreign')])
        self.assertEqual(self.w.objects,old)
        self.assertEqual(self.w.latest_perception_step,4)
        with self.store.connection() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM world_history WHERE entity='late_stream' AND control_step=3").fetchone())

    def test_unannounced_skip_is_not_coalescing(self):
        self.expose(4)
        self.commit_sample(4)
        self.assertEqual(self.w.error,'tracking_continuity_lost')

    async def test_timeout_and_reset(self):
        self.expose(4)
        self.k.config.kernel['perception_wait_s']=.015
        with self.assertRaisesRegex(AgenticError,'perception_timeout'):
            await self.w.require_current(self.row,'perception.locate')
        self.w.reset('other')
        self.assertEqual(self.w._demands,{})
        self.assertFalse(self.w._protected_ops)
        self.assertIsNone(self.w._next_frame())

    def test_lift_release_protected_and_reset(self):
        for name in ('robot.move_tip','robot.set_gripper'):
            op=NS(id='real-'+name,task_id=self.key,state='running',capability=name,result=None)
            self.w.on_operation(op)
            self.assertIn(op.id,self.w._protected_ops)

    def test_position_resolution_and_axis_symmetry(self):
        def sample(x,yaw):return dict(center_m=[x,0.,.1],yaw_rad=yaw)
        change=lambda d,y:self.w.pose_change(sample(0,0),sample(d,y),.005)['changed']
        self.assertFalse(change(.004,math.pi))
        self.assertTrue(change(.005,0))
        self.assertTrue(change(.001,.105))

    def test_small_centroid_drift_still_requires_current_scene_check(self):
        def obj(x,width=.026):
            return dict(center_m=[x,0.,0.],extent_m=[.104,width,.03],yaw_rad=0.)
        a,b=obj(0.),obj(.0096)
        limit=self.w.contact_resolution(a,b,.005)
        self.assertTrue(self.w.pose_change(a,b,.005)['changed'])
        self.assertFalse(self.w.pose_change(a,b,limit)['changed'])
        self.assertTrue(self.w.pose_change(a,obj(.013),limit)['changed'])
        self.assertTrue(self.w.pose_change(a,dict(b,yaw_rad=.11),limit)['changed'])
        self.assertEqual(self.w.contact_resolution(a,obj(.01,.008),.005),.005)
        self.assertEqual(self.w.contact_resolution(a,{},.005),.005)

    def test_new_geometry_once_not_new_handle(self):
        missing=dict(id='1',capability='perception.locate',state='succeeded',
                     params=dict(target=dict(name='a')),result=dict(status='UNKNOWN',reason='not_found'))
        found=dict(id='2',capability='perception.locate',state='succeeded',
            result=dict(status='PASS',object_id='b',center_m=[.2,0.,.1],observation_id=self.w.robot['artifact_id']))
        self.assertIsNone(execution_outcome(self.row,self.w,[missing,found]))
        self.assertNotIn('execution_block',self.row['grasp_recovery'])
        for n in range(2):
            found['result']['object_id']=str(n)
            stop=execution_outcome(self.row,self.w,[missing,found])
        self.assertEqual(stop['code'],'execution_no_progress')

    def test_admission_fences_check_to_dispatch(self):
        owner=dict(self.owner,sws_exposure='outdated')
        op=NS(owner=owner,id='old',task_id=self.key)
        with self.assertRaisesRegex(AgenticError,'scene_changed_since_observation'):
            self.k.effects.before(op,self.r.motion,dict(self.r.plan['contact']))

    async def test_replacement_native_planner_only(self):
        old=dict(self.r.plan,object_id='item',approach=checked.waypoint(.1,.12))
        new=dict(old,candidate_id='new',approach=checked.waypoint(.12,.12),contact=checked.waypoint(.12,.02))
        calls=[]
        def submit(key,name,args,**kw):
            calls.append(name)
            self.w.bindings['updated']=dict(owner_acb=self.key,plan_operation='updated')
            return 'updated'
        agent=self.k.acbs.agent
        with (patch.object(self.k.effects,'grip_operation',return_value=None),
              patch.object(self.w,'selected_waypoint',return_value=('plan',old,'approach')),
              patch.object(self.w,'measurement',return_value=dict(instance_id='updated-id')),
              patch.object(self.w,'check_pickup',AsyncMock(return_value=dict(status='STALE'))),
              patch.object(self.k.scheduler,'submit',submit),
              patch.object(agent,'wait_op',AsyncMock(return_value=dict(status='PASS',operation_plan=new)))):
            owner,params=await agent._fresh_pick(self.row,self.owner,old['approach'])
            self.assertEqual(params,new['approach'])
            self.assertEqual(owner['sws_exposure'],self.w.robot['artifact_id'])
            with self.assertRaisesRegex(AgenticError,'execution_no_progress'):
                await agent._fresh_pick(self.row,self.owner,old['approach'])
        self.assertEqual(calls,['grasp.plan'])
        self.assertEqual(self.store.read(self.key)['spent']['model_calls'],0)

    async def test_replacement_motion_does_not_spend_next_exposures_wait(self):
        agent=self.k.acbs.agent
        old=dict(self.r.plan,object_id='item',approach=checked.waypoint(.1,.12))
        new=dict(old,candidate_id='new',contact=checked.waypoint(.12,.02))
        clock=NS(now=time.time())
        clock.time=lambda:clock.now
        self.w.bindings['grasp.plan']={}
        async def reply(key,op):
            if op=='grasp.plan':
                clock.now+=35
                return dict(status='PASS',operation_plan=new)
            self.assertEqual(op,'robot.move_tip')
            clock.now+=10
            self.w.robot=dict(self.w.robot,artifact_id='after-approach')
            return dict(target_reached=True)
        def submit(key,name,args,**kw):return name
        check=AsyncMock(side_effect=[dict(status='STALE'),dict(status='PASS')])
        with (patch('agentic.execution.acb.planning.time',clock),
              patch.object(self.k.effects,'grip_operation',return_value=None),
              patch.object(self.w,'selected_waypoint',return_value=('plan',old,'contact')),
              patch.object(self.w,'require_current',AsyncMock(side_effect=lambda *_:self.w.robot)),
              patch.object(self.w,'_owns_frame',return_value=True),
              patch.object(self.w,'measurement',return_value=dict(instance_id='item')),
              patch.object(self.w,'check_pickup',check),
              patch.object(self.k.scheduler,'submit',submit),
              patch.object(agent,'wait_op',reply)):
            owner,params=await agent._fresh_pick(self.row,self.owner,old['contact'])
        self.assertEqual((owner['sws_exposure'],params),('after-approach',new['contact']))
        self.assertEqual(check.await_count,2)

    async def test_commit_time_does_not_refresh_earlier_capture(self):
        self.expose(5)
        self.commit_sample(3)
        timing=self.w.get_current_state()['perception_timing']
        self.assertEqual(timing['step'],3)
        self.assertFalse(timing['current'])
        self.assertGreater(timing['age_s'],.7)
        self.assertLess(timing['captured_at'],timing['finished_at'])
        self.assertLess(timing['finished_at'],timing['committed_at'])

    async def test_held_non_target_update_rechecks_without_mutating_route(self):
        route=dict(self.r.plan)
        rel=dict(subject='item',source_handle='source')
        frame=self.w.robot['artifact_id']
        self.w.objects['other']=dict(status='observed',visible=True,last_seen_step=2,
            artifact_id=frame,object_id='other',instance=dict(instance_id='observed',center_m=[.02,0.,0.],yaw_rad=0.))
        with self.store.transaction() as db:
            db.execute('INSERT INTO native_inputs VALUES(?,?)',('carry',json.dumps(route['transit'])))
        op=NS(task_id=self.key,id='carry',capability='robot.move_tip')
        worker=AsyncMock(return_value=dict(status='PASS'))
        old=dict(center_m=[0.,0.,0.],yaw_rad=0.,instance_id='source')
        self.k.config.vision.update(kinematics_urdf='fixture',geometry_python='fixture')
        with (patch.object(self.w,'_active_route',return_value=route),
              patch.object(self.w,'resource',return_value=(NS(artifact='frame0',instance='item'),{})),
              patch.object(self.w,'permits_segment',return_value=True),
              patch.object(self.w,'measurement',return_value=old),
              patch('agentic.kernel.services.physical_evidence.cpu_geometry',worker)):
            await self.w.check_scene_changes(op,rel,.005)
            self.assertEqual(worker.await_args.args[2]['changed_instances'],['observed'])
            self.assertEqual(route,self.r.plan)
            worker.return_value=dict(status='UNKNOWN',reason='arm_collision')
            with self.assertRaisesRegex(AgenticError,'pose_precondition'):
                await self.w.check_scene_changes(op,rel,.005)
