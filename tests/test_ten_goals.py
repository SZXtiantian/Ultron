import runpy
import unittest
from pathlib import Path


class IndependentTransfers(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        self.retry=runpy.run_path(str(path))['retry_unattempted']
        self.book=dict(active=None,attempts={},blocked={},completed={'prior':1})

    def test_prioritize_measured_drift_without_selecting_a_distorted_body(self):
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        select=runpy.run_path(str(path))['next_transfer']
        item=dict(name='x',extent_m=[.1,.03,.03],center_m=[.2,.1,.02])
        queue=['static','hidden','drifting']
        init=dict.fromkeys(queue,item)
        current=dict(init,hidden=dict(item,center_m=[.5,.1,.23]))
        self.assertEqual(select(queue,init,current,.005),'static')
        current.update(drifting=dict(item,center_m=[.18,.1,.02]))
        self.assertEqual(select(queue,init,current,.005),'drifting')

    def test_edge_priority_uses_orientation_and_observed_drift(self):
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        mod=runpy.run_path(str(path))
        boundary=([[-1,0,0],[0,-1,0],[1,0,-1],[0,1,-1]],(480,640))
        body=dict(name='x',extent_m=[.10,.03,.03],center_m=[.07,.25,.02],
                  yaw_rad=0,region=dict(bounds=[20,30,40,60]))
        margin=mod['support_margin']
        self.assertAlmostEqual(margin(body,boundary),.02)
        self.assertAlmostEqual(margin(dict(body,yaw_rad=1.57079632679),boundary),.20)
        self.assertIsNone(margin(dict(body,region=dict(bounds=[0,0,40,60])),boundary))
        queue=['large','far','near']
        initial=dict.fromkeys(queue,body)
        select=mod['next_transfer']
        distances=dict(near=.02,far=.12)
        self.assertEqual(select(queue,initial,initial,.005,distances,first=True),'near')
        self.assertEqual(select(queue,initial,initial,.005,distances),'large')
        moved=dict(body,center_m=[.05,.25,.02])
        self.assertEqual(select(queue,initial,dict(initial,far=moved),.005,distances),'far')
        self.assertEqual(select(queue,initial,dict(initial,near=moved,far=moved),.005,distances),'near')
        self.assertEqual(select(queue,initial,initial,.005,None,first=True),'large')

    def test_support_rank_follows_cross_section_not_name_or_length(self):
        import numpy as np
        from types import SimpleNamespace as NS
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        rank=runpy.run_path(str(path))['support_demand']
        def measure(name,length,width,height):
            pts=np.indices((length,width)).reshape(2,-1).T*.005
            cloud=np.column_stack((pts,np.full(len(pts),height)))
            world=NS(_array=lambda *args:cloud)
            item=dict(name=name,extent_m=[length*.005,width*.005,height],
                      point_cloud_ref='p',observation_id='now',support_z_m=0.)
            return rank(world,item,.005)
        thick=measure('a',12,7,.035)
        thin=measure('b',28,4,.020)
        self.assertLess(thick[1],thin[1])
        self.assertGreater(thick,thin)
        self.assertEqual(thick,measure('b',12,7,.035))
        self.assertEqual(thin,measure('a',28,4,.020))

    def test_carry_suffix_has_no_new_pickup(self):
        folder=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals'
        resume=runpy.run_path(str(folder/'b05-ten.py'))['resume_transfer']
        point=dict(position_m=[.3,.1,.15],orientation_xyzw=[1.,0.,0.,0.],speed_scale=1.)
        code=resume((folder/'policy-all.py').read_text(),'source','plan',
                    dict(clearance=point,transit=point,open_steps=6))
        compile(code,'<suffix>','exec')
        self.assertNotIn('sdk.grasp.plan',code)
        self.assertNotIn('opening=0.0',code)
        self.assertIn('supported_by',code)

    def test_model_receives_set_down_requirement(self):
        from agentic.execution.acb.context import project
        plan=dict(candidate_index=0,plate_destination=True,place_on_support=True,open_steps=3)
        visible=project(dict(operation_plan=plan,candidates=[]))['operation_plan']
        self.assertTrue(visible['place_on_support'])
        self.assertEqual(visible['open_steps'],3)

    def test_checked_set_down_in_resumed_policy(self):
        import asyncio
        from types import SimpleNamespace as NS
        folder=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals'
        resume=runpy.run_path(str(folder/'b05-ten.py'))['resume_transfer']
        def point(z):
            return dict(position_m=[.3,.1,z],orientation_xyzw=[1.,0.,0.,0.],speed_scale=1.)
        path=dict(transit=point(.13),release=point(.08),open_steps=3,place_on_support=True)
        code=resume((folder/'policy-all.py').read_text(),'source','plan',path)
        scope={}
        exec(code,scope)
        async def invoke(*args,**kw):return {}
        async def move(**pose):
            z=pose['position_m'][2]
            calls.append(z)
            return dict(target_reached=z!=miss,command_completed=True)
        async def aperture(**params):
            calls.append(('open',params['opening']))
            return dict(target_reached=True,plate_retreat=point(.14))
        async def snapshot():return dict(artifact_id='after')
        async def verify(**args):
            calls.append(args['effect'])
            return dict(status=verdict)
        sdk=NS(invoke=invoke,robot=NS(move_tip=move,set_gripper=aperture,snapshot=snapshot),
               evidence=NS(verify=verify))
        for miss,verdict,expected in [(.13,'PASS',[.13]),(.08,'PASS',[.13,.08]),
                                     (None,'PASS',[.13,.08,('open',1.),.14,'supported_by']),
                                     (None,'FAIL',[.13,.08,('open',1.),.14,'supported_by'])]:
            calls=[]
            result=asyncio.run(scope['main'](sdk,None))
            self.assertEqual(calls,expected)
            self.assertEqual(result['done'],['source'] if not miss and verdict=='PASS' else [])

    def test_no_candidate_needs_independent_progress_and_remaining_budget(self):
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        resume=runpy.run_path(str(path))['revisit_no_candidate']
        book=dict(self.book,blocked={'x':'no_legal_candidate'},attempts={'x':['a']},
                  elapsed=1.,calls=0,by_target={},stalls=0)
        self.assertFalse(resume(book,'x',{'prior'}))
        self.assertFalse(resume(dict(book,elapsed=181),'x',set()))
        self.assertTrue(resume(book,'x',set()))
        self.assertEqual(book['attempts']['x'],['a'])
        book['blocked']['x']='no_legal_candidate'
        self.assertFalse(resume(book,'x',set()))

    def test_rebinding_requires_one_unclaimed_observation_in_original_region(self):
        from types import SimpleNamespace as NS
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        resolve=runpy.run_path(str(path))['replacement_target']
        initial=dict(name='item',center_m=[.3,.1,.02],extent_m=[.07,.03,.03])
        record=dict(visible=True,status='observed',track_id=7,session_id='s')
        world=NS(objects={'a':record},session_id='s',measurement=lambda k:initial)
        self.assertEqual(resolve(world,initial,set()),'a')
        self.assertIsNone(resolve(world,initial,{'a'}))
        world.objects['b']=dict(record,track_id=8)
        self.assertIsNone(resolve(world,initial,set()))
        self.assertIsNone(resolve(world,dict(initial,center_m=[.5,.1,.02]),{'b'}))

    def test_requires_independent_progress(self):
        self.assertFalse(self.retry(self.book,'skipped',{'prior'}))
        self.book['completed']['other']=2
        self.assertTrue(self.retry(self.book,'skipped',{'prior'}))

    def test_no_second_pick_for_attempted_held_or_blocked_target(self):
        for item in (dict(active={'grip':'g'}),dict(attempts={'x':['grip']}),
                     dict(blocked={'x':'limit'}),dict(completed={'x':1})):
            self.assertFalse(self.retry(dict(self.book,**item),'x',set()))


class RemainingGoals(unittest.TestCase):
    def setUp(self):
        from agentic.execution.acb.planning import transfer_evidence, revisit_transfer
        from agentic.kernel.services.physical_evidence import recovery_book
        self.book=recovery_book({},'episode')
        self.view=dict(name='tool',center_m=[.35,-.05,.016],extent_m=[.12,.03,.03])
        self.plate=dict(center_m=[.4,.18,.01],extent_m=[.22,.22,.01])
        self.robot=dict(step=51,tcp_position_m=[.35,-.05,.06])
        self.old=transfer_evidence('x',{'x':self.view},self.robot,'pose_precondition')
        self.book.update(initial_views={'x':self.view},deferred={'x':self.old},pose_resolution=.005)
        self.check=lambda:revisit_transfer(self.book,'x',{'x':self.view},self.plate,self.robot)

    def test_legacy_deferred_alias_cannot_abort_other_revisits(self):
        self.book['initial_views'].pop('x')
        self.assertIsNone(self.check())

    def test_untouched_slot_requires_distant_real_close_and_original_body(self):
        from types import SimpleNamespace as NS
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        untouched=runpy.run_path(str(path))['untouched_slot']
        item=dict(self.view,raw_object_id='x',canonical_object_id='x')
        frame=dict(operation_id='grip',tcp_position_m=[.4,.15,.01],step=2,artifact_id='close')
        w=NS(frames={2:frame},measurement=lambda k,f:item)
        receipt=dict(grip='grip',step=10)
        self.assertTrue(untouched(w,item,self.view,receipt))
        frame['tcp_position_m']=self.view['center_m']
        self.assertFalse(untouched(w,item,self.view,receipt))
        self.assertFalse(untouched(w,item,self.view,dict(receipt,grip='other')))

    def test_visible_again_with_no_new_success(self):
        self.old['center']=None
        self.robot['step']+=1
        self.assertEqual(self.check(),'observation_restored')

    def test_frame_id_or_unrelated_success_not_progress(self):
        self.robot.update(step=62,artifact_id='fresh')
        self.book['completed']['other']={}
        self.assertIsNone(self.check())

    def test_different_start_can_revisit_once(self):
        self.robot.update(step=96,tcp_position_m=[.42,.16,.13])
        self.assertEqual(self.check(),'new_approach_start')
        self.book['return_visits']={'x':{'step':96}}
        self.assertIsNone(self.check())

    def test_changed_object_but_stale_frame(self):
        self.old['center']=[.39,-.05,.016]
        self.assertIsNone(self.check())
        self.robot['step']+=1
        self.assertEqual(self.check(),'target_moved')

    def test_partly_hidden_end_can_be_replanned(self):
        self.robot.update(step=79,tcp_position_m=[.42,.16,.13])
        self.view=dict(self.view,extent_m=[.10,.03,.03])
        self.assertTrue(self.check())
        self.view=dict(self.view,extent_m=[.04,.03,.03])
        self.assertIsNone(self.check())

    def test_partial_and_mixed_track_not_retried(self):
        self.robot.update(step=96,tcp_position_m=[.42,.16,.13])
        for h in (.01,.28):
            self.view=dict(self.view,extent_m=[.12,.03,h])
            self.assertIsNone(self.check())

    def test_preserves_limits_and_grip(self):
        self.robot.update(step=96,tcp_position_m=[.42,.16,.13])
        for field,x in [('completed',{'x':1}),('active',{'target':'y','since':1}),
                        ('attempts',{'x':['g']}),('calls',6),('elapsed',181),('stalls',2),
                        ('blocked',{'x':'unsafe_reset'})]:
            prior=self.book[field]
            self.book[field]=x
            self.assertIsNone(self.check(),field)
            self.book[field]=prior

    def test_released_only_after_measured_outside(self):
        self.robot.update(step=96,tcp_position_m=[.42,.16,.13])
        self.book['attempts']['x']=['one']
        self.old.update(reason='plate_support_uncertain',center=[.41,.19,.05])
        self.assertIsNone(self.check())
        self.old['reason']='plate_outside'
        self.assertEqual(self.check(),'target_moved')
        self.book['attempts']['x']+=['two','three']
        self.assertIsNone(self.check())
