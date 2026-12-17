"""Plate area is checked by the real Kernel on the aperture call, with no arm motion."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import numpy as np
import test_unknown_transport as transport
import test_plate_release as plates
from agentic.kernel.catalog import builtin
from agentic.kernel.permissions import Permissions
from agentic.sdk.contracts import CONTRACTS

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
import transfer_planning as tp
from instance_geometry import plate_outcome
sys.path.pop(0)


class FootprintOnly(unittest.TestCase):
    def setUp(self):
        self.floor=plates.grid(range(-50,51),range(-50,51))
        self.body=plates.grid(range(-49,51),range(-6,6),.11)

    def evaluate(self,body):
        held=dict(grip_operation_id='g',payload={'step':9})
        result=tp.immediate_plate(held,NS(points_m=body),NS(points_m=self.floor),
                                  NS(payload_stats=dict(grip='g')))
        self.assertNotIn('candidates',result)
        return result

    def test_only_similarly_reliable_plate_transfers_prefer_upright(self):
        paths=[dict(candidate_index=i,plate_destination=True) for i in range(2)]
        c=[dict(reliability_score=.607,approach_direction=[.63,0,-.776],
                robustness=dict(quality_samples=[.60,.64])),
           dict(reliability_score=.597,approach_direction=[0,0,-1])]
        self.assertEqual(tp.prefer_upright_plate(paths,c),paths[::-1])
        c[1]['reliability_score']=.50
        self.assertEqual(tp.prefer_upright_plate(paths,c),paths)
        c[1]['reliability_score']=.597
        paths[0]['plate_destination']=False
        self.assertEqual(tp.prefer_upright_plate(paths,c),paths)

    def test_leave_contiguous_space_for_the_remaining_load(self):
        dst=NS(points_m=self.floor)
        def body(r):
            return NS(points_m=plates.grid(range(-r,r+1),range(-r,r+1),.02),
                      center_m=np.zeros(3),extent_m=[r*.002,r*.002,.01])
        sites=[(0.,np.zeros(2),0.,.05),(.01,np.array([.03,0.]),0.,.02)]
        args=(sites,dst,body(5))
        future=[body(18)]
        ranked,log=tp.reserve_plate_space(*args,self.floor,future,.005)
        self.assertIs(ranked[0],sites[1])
        self.assertGreater(log[0]['remaining_fit_fractions'],log[1]['remaining_fit_fractions'])
        # Real displacement into this slot changes the preferred site.
        occupied=np.vstack((self.floor,body(5).points_m+[.03,0.,0.]))
        ranked,_=tp.reserve_plate_space(*args,occupied,future,.005)
        self.assertIs(ranked[0],sites[0])
        self.assertIs(tp.reserve_plate_space(*args,self.floor,[],.005)[0],sites)

    def test_support_uses_contacts_not_outline_or_category(self):
        cloud=plates.grid(range(-16,17,4),range(-16,17,4))
        flat=tp.support_margins(cloud,lambda xy:np.zeros(len(xy)),.005)
        self.assertGreater(min(flat),.005)
        # Same footprint, but only the left edge rests on a raised ledge.
        ledge=tp.support_margins(cloud,lambda xy:.02*(xy[:,0]<-.006),.005)
        self.assertLess(max(ledge),0.)
        self.assertEqual(tp.support_margins(cloud,lambda xy:np.full(len(xy),-np.inf),.005),[])

    def test_reorient_for_measured_strip_keep_original_and_bound_search(self):
        from ladder_geometry import Detection
        cloud=plates.grid(range(-30,31),range(-6,7),.01)
        target=Detection('unknown',cloud.mean(0),np.array([.06,.012,.01]),0.,.01,cloud)
        plate=NS(points_m=self.floor,top_m=.004,name='plate')
        scene=self.floor.copy()
        scene[np.abs(scene[:,0])>.021,2]=.025
        obstacle=NS(points=scene)
        old=tp._natural_sites(plate,target,obstacle)
        ranked,log=tp.reserve_plate_space(old,plate,target,scene,[],.005,obstacle=obstacle)
        self.assertEqual(len(ranked),len(old))
        self.assertAlmostEqual(abs(log[0]['turn_rad']),np.pi/2)
        self.assertEqual(log[0]['clear_fraction'],1.)
        self.assertTrue(any(not row['turn_rad'] for row in log))
        np.testing.assert_array_equal(cloud,target.points_m)
        self.assertEqual(target.yaw_rad,0.)

    def test_new_heading_rotates_tcp_offset_and_rechecks_open(self):
        from ladder_geometry import Detection
        from scipy.spatial.transform import Rotation
        points=plates.grid(range(-30,31),range(-6,7),.01)
        load=Detection('unit',points.mean(0),np.array([.06,.012,.01]),0.,.01,points)
        plate=NS(points_m=self.floor,top_m=.004,name='plate')
        points=self.floor.copy()
        points[np.abs(points[:,0])>.021,2]=.025
        seen=[]
        def check(q,opening):
            seen.append(opening)
            return True
        obstacle=NS(points=points,removed={},arm_clear=check,payload_clear=lambda *a:True,
                    poses=lambda *a:{'finger':np.eye(4)},meshes={'finger':[np.zeros((1,3))]})
        model=NS(urdf='test',current=np.zeros(6),bounds=(-np.ones(6),np.ones(6)),
                 solve_rotation=lambda p,r,seed:dict(status='FEASIBLE',joints_rad=[p[2]]*6,
                     translation_error_m=0.,rotation_error_rad=0.))
        stamp=dict(proprioception=dict(workspace_min_m=[-1.]*3,workspace_max_m=[1.]*3))
        c=dict(position_m=[.01,0.,.01],orientation_xyzw=[0,0,0,1],
               approach_m=[.01,0.,.08],inspection_m=[.01,0.,.085])
        with patch('observed_collision.ObservedCollision',return_value=obstacle):
            paths,search=tp._natural_paths(dict(candidates=[c]),dict(observation_id='f',object_id='x'),
                 load,plate,dict(object_id='y'),None,model,stamp,dict(max_step_m=.04),
                 np.zeros(3),Rotation.identity(),None,None,reserve=[])
        path,=paths
        pose=path['transit']
        angle=Rotation.from_quat(pose['orientation_xyzw'])
        self.assertAlmostEqual(angle.magnitude(),np.pi/2)
        np.testing.assert_allclose((pose['position_m']+angle.apply([-.01,0,0]))[:2],
                                   path['drop']['center_xy_m'],atol=1.e-10)
        self.assertEqual(path['inspection']['orientation_xyzw'],[0,0,0,1])
        self.assertEqual(path['opening_samples'],17)
        self.assertIn(.5,seen)
        self.assertTrue(path['place_on_support'])
        self.assertEqual(pose['position_m'][:2],path['release']['position_m'][:2])
        self.assertEqual(pose['orientation_xyzw'],path['release']['orientation_xyzw'])
        self.assertGreater(pose['position_m'][2],path['release']['position_m'][2])
        self.assertAlmostEqual(path['drop']['bottom_gap_m'],.008)
        self.assertGreater(path['retreat']['position_m'][2],path['release']['position_m'][2])

        # A collision midway through opening at the lower pose must reject
        # that placement, even when opening at transit would have been safe.
        obstacle.arm_clear=lambda q,o:o!=.5 or q[0]>.035
        with patch('observed_collision.ObservedCollision',return_value=obstacle):
            paths,search=tp._natural_paths(dict(candidates=[c]),dict(observation_id='f',object_id='x'),
                 load,plate,dict(object_id='y'),None,model,stamp,dict(max_step_m=.04),
                 np.zeros(3),Rotation.identity(),None,None,reserve=[])
        self.assertEqual(paths,[])
        self.assertGreater(search['rejected']['opening_collision'],0)

    def test_support_uses_observed_height_under_rotated_load(self):
        load=NS(points_m=self.body,center_m=self.body.mean(0))
        points=self.floor.copy()
        points[points[:,1]>.03,2]=.02
        points[points[:,1]>.048,2]=np.nan
        def floor(turn,cloud):
            return tp.landing_surface(load,np.zeros(2),turn,cloud,.005)
        self.assertAlmostEqual(floor(0.,points),0.)
        self.assertAlmostEqual(floor(np.pi/2,points),.02)
        self.assertIsNone(floor(0.,points[points[:,1]>.03]))
        high=np.vstack([points,[0.,0.,.12]])
        self.assertAlmostEqual(floor(0.,high),0.)
        self.assertEqual(high[-1,2],.12)

    def test_flat_tool_checks_entry_corridor_before_pick(self):
        tool=NS(points_m=self.body,center_m=np.zeros(3),extent_m=[.100,.020,.010])
        site=np.array([.25,0.])
        depth=np.array([[.18,.04,.07],[.18,.09,.2],[.04,0.,.15]])
        self.assertEqual(tp.plate_entry_height(tool,site,depth,.04),.07)
        self.assertEqual(tp.plate_entry_height(tool,site,depth[1:],.04),.04)
        self.assertEqual(tp.plate_entry_height(tool,site,depth,.10),.10)
        tool.extent_m=[.100,.020,.030]
        self.assertEqual(tp.plate_entry_height(tool,site,depth,.04),.04)

    def test_prefer_clear_lane_over_pile_before_pickup(self):
        plate=NS(name='plate',points_m=self.floor,top_m=.005)
        load=NS(points_m=self.body*.6,center_m=np.zeros(3),yaw_rad=0.)
        scene=NS(points=np.vstack([self.floor,[0.,0.,.03]]))
        sites=tp._natural_sites(plate,load,scene)
        self.assertEqual(len(sites),5)
        self.assertGreater(abs(sites[0][1][1]),.015)
        self.assertLess(sites[0][2],.03)

    def test_measured_drop_is_independent_of_object_overlap(self):
        for xyz,allowed in [([0,0,.09],True),([.07,0,.09],False),([0,0,-.01],False)]:
            check,_,_=tp.plate_projection(self.floor,self.body+[.13,0,0],.8,
                                          correction=False,drop_point=xyz)
            self.assertEqual(check['tcp_over_plate'],allowed)
            self.assertFalse(check['area_ok'])
            self.assertEqual(check['overlap'],0.)

    def test_tip_and_floor_straddling_a_raster_boundary(self):
        # A raised rim shifts the grid origin without adding floor support.
        p=np.vstack([self.floor,[-.0508,0.,.01]])
        for x,inside in [(.0503,True),(.0506,False),(.0508,False)]:
            check,_,_=tp.plate_projection(p,None,.8,drop_point=[x,0.,.08])
            self.assertEqual(check['tcp_over_plate'],inside)
            self.assertIsNone(check['overlap'])

    def test_tip_check_without_payload_does_not_claim_an_area(self):
        for x,ok in [(0.,True),(.25,False)]:
            meta,_,_=tp.plate_projection(self.floor,None,.8,drop_point=[x,0,.1])
            self.assertIsNone(meta['overlap'])
            self.assertIsNone(meta['area_ok'])
            self.assertEqual(meta['tcp_over_plate'],ok)
        with self.assertRaises(ValueError):
            tp.plate_projection(self.floor,None,.8)

    def test_old_shape_cannot_veto_measured_target_at_reached_plate(self):
        live=plates.grid(range(-15,16),range(-6,6),.11)
        body=np.vstack([live,self.body+[.12,0.,0.]])
        scene=NS(payload_stats=dict(grip='g'),pickup_residual=.03,recent_count=len(live))
        held=dict(grip_operation_id='g',payload=dict(error_m=.005))
        check=lambda:tp.immediate_plate(held,NS(points_m=body),NS(points_m=self.floor),scene)
        self.assertEqual(check()['status'],'UNKNOWN')
        held['reached_transit']=dict(tcp=[0,0,.12])
        result=check()
        self.assertEqual(result['status'],'PASS')
        self.assertEqual(result['plate_check']['basis'],'measured_transit')
        self.assertFalse(result['plate_check']['area_ok'])
        held['reached_transit']['tcp']=[.13,0.,.12]
        self.assertEqual(check()['status'],'UNKNOWN')

    def test_live_target_required_without_prior_positive(self):
        import instance_geometry as ig
        import tempfile
        args=dict(operation='plate_overlap',before='im',destination_id='dst',
                  _held=dict(plate_overlap=.8,reached_transit=dict(instance='src',producer='item',
                            tcp=[0,0,.1],require_live_overlap=True)))
        def evaluate(offset):
            def detect(store,key,instance):
                points=self.floor if instance=='dst' else self.body+[offset,0,0]
                return NS(points_m=points,name='plate'),dict(observation_id=key,step=4,object_id='item')
            with tempfile.TemporaryDirectory() as tmp,patch.object(ig,'detection',detect):
                (Path(tmp)/'im').mkdir()
                (Path(tmp)/'im/metadata.json').write_text('{"step":4}')
                return ig.plan(Path(tmp),args,None,None)
        self.assertEqual(evaluate(.02)['status'],'PASS')
        self.assertEqual(evaluate(.021)['status'],'UNKNOWN')
        self.assertEqual(evaluate(.2)['status'],'UNKNOWN')
        args['_held']['reached_transit']['tcp']=[.2,0,.1]
        self.assertEqual(evaluate(0)['status'],'UNKNOWN')

    def test_shared_surface_requires_same_reached_instance_tcp_and_footprint(self):
        import instance_geometry as ig
        import tempfile
        reached=dict(instance='src',producer='item',tcp=[0,0,.1])
        held=dict(plate_overlap=.8,grip_operation_id='g',reached_transit=reached,
                  payload=dict(members=[dict(instance_id='src',object_id='item')]))
        args=dict(operation='plate_overlap',before='im',destination_id='dst',_held=held)
        def evaluate(offset,reason='no_confirmed_payload_surface'):
            def detect(store,key,instance):
                points=self.floor if instance=='dst' else self.body+[offset,0,0]
                return NS(points_m=points,name='plate'),dict(observation_id=key,step=4,object_id='item')
            with tempfile.TemporaryDirectory() as tmp,patch.object(ig,'detection',detect),patch.object(
                    ig,'payload_scene',side_effect=ValueError(reason)):
                (Path(tmp)/'im').mkdir()
                (Path(tmp)/'im/metadata.json').write_text('{"step":4}')
                return ig.plan(Path(tmp),args,lambda path:(None,None),None)
        self.assertEqual(evaluate(.02)['status'],'PASS')
        self.assertEqual(evaluate(.021)['status'],'UNKNOWN')
        with self.assertRaisesRegex(ValueError,'payload_binding_mismatch'):evaluate(0,'payload_binding_mismatch')
        for other in (None,dict(reached,instance='other'),dict(reached,producer='foreign')):
            held['reached_transit']=other
            with self.assertRaisesRegex(ValueError,'no_confirmed_payload_surface'):evaluate(0)

    def test_occluding_arm_does_not_move_the_aim_to_a_rim_fragment(self):
        visible=self.floor[self.floor[:,0]<-.03]
        tip=NS(points_m=visible,top_m=.001)
        load=NS(points_m=self.body*.25,center_m=np.zeros(3),yaw_rad=0.)
        obstacle=NS(points=np.array([[0.,0.,.045]]))
        sites=tp._natural_sites(tip,load,obstacle,np.zeros(2))
        self.assertEqual(len(sites),1)
        np.testing.assert_equal(sites[0][1],[0.,0.])
        self.assertEqual(sites[0][2],.045)
        self.assertFalse(tp._natural_sites(tip,load,NS(points=visible),np.zeros(2)))

    def test_disconnected_background_is_not_a_mobile_extension(self):
        from dataclasses import replace
        from ladder_geometry import Detection
        from instance_geometry import pickup_body
        body=self.body.copy()
        body[:,2]=np.linspace(0,.04,len(body))
        raw=np.vstack([body,[0.,0.,-.10],[0.,0.,.13]])
        obj=Detection('tool',np.zeros(3),[.1,.01,.04],0.,.036,raw)
        new=pickup_body(obj,dict(support_z_m=0.))
        np.testing.assert_equal(new.points_m,body)
        self.assertEqual(len(obj.points_m),len(body)+2)
        self.assertIs(pickup_body(obj,{}),obj)
        solid=replace(obj,points_m=np.vstack([body,body[:30]+[0.,0.,.1]]))
        self.assertIs(pickup_body(solid,dict(support_z_m=0.)),solid)

    def test_79(self):
        r=self.evaluate(self.body+[.021,0.,0.])
        self.assertEqual(r['plate_check']['overlap'],.79)
        self.assertEqual(r['plate_check']['action'],'hold')
        self.assertNotEqual(r['status'],'PASS')

    def test_80(self):
        r=self.evaluate(self.body+[.020,0.,0.])
        self.assertEqual(r['plate_check']['overlap'],.8)
        self.assertEqual(r['status'],'PASS')

    def test_85(self):
        r=self.evaluate(self.body+[.015,0.,0.])
        self.assertEqual(r['plate_check']['overlap'],.85)
        self.assertEqual(r['status'],'PASS')

    def test_100_no_descent_even_if_arm_path_blocked(self):
        with patch('observed_collision.ObservedCollision.arm_clear',side_effect=AssertionError), \
             patch('observed_collision.ObservedCollision.payload_clear',side_effect=AssertionError), \
             patch.object(tp,'_plate_plan',side_effect=AssertionError),patch.object(tp,'_natural_paths',side_effect=AssertionError):
            r=self.evaluate(self.body)
        self.assertEqual(r['plate_check']['overlap'],1.)
        self.assertEqual(r['plate_check']['action'],'open')
        self.assertNotIn('operation_plan',r)

    def test_outside(self):
        r=self.evaluate(self.body+[.150,0.,0.])
        self.assertEqual(r['plate_check']['overlap'],0.)
        self.assertNotEqual(r['status'],'PASS')

    def test_entire_surface(self):
        head=plates.grid(range(51,86),range(-25,26))
        self.assertEqual(self.evaluate(self.body)['status'],'PASS')
        self.assertNotEqual(self.evaluate(np.vstack((self.body,head)))['status'],'PASS')

    def test_actual_rotation_changes_projection(self):
        self.assertEqual(self.evaluate(self.body+[.03,0.,0.])['status'],'UNKNOWN')
        self.assertEqual(self.evaluate(self.body[:,[1,0,2]]+[.03,0.,0.])['status'],'PASS')

    def test_occluded_interior_reuses_measured_floor_only_on_matched_rim(self):
        ref=dict(frame='before',instance='plate',resolution=.005)
        args=dict(before='now',_plate_reference=ref)
        xy=self.floor[:,:2]
        plate=NS(name='plate',points_m=self.floor[np.linalg.norm(xy,axis=1)<=.05])
        covered=plate.points_m[abs(plate.points_m[:,1])>.009]
        live=NS(name='plate',points_m=covered)
        with patch('instance_geometry.detection',return_value=(plate,{})):
            match=tp.plate_reference(None,args,live)
            self.assertIs(match,plate.points_m)
            self.assertIsNone(tp.plate_reference(None,args,live,planning=True))
            for offset in ([.02,0.,0.],[0.,0.,.016]):
                self.assertIsNone(tp.plate_reference(None,args,NS(name='plate',points_m=covered+offset)))
            partial=NS(name='plate',points_m=covered[covered[:,0]<.01])
            self.assertIsNone(tp.plate_reference(None,args,partial))
            np.testing.assert_allclose(tp.plate_reference(None,args,partial,planning=True),[0,0],atol=.001)
        held=dict(grip_operation_id='g',payload={'step':2})
        target=NS(points_m=plates.grid(range(-25,26),range(-4,5),.06))
        scene=NS(payload_stats=dict(grip='g'))
        self.assertEqual(tp.immediate_plate(held,target,live,scene)['status'],'UNKNOWN')
        self.assertEqual(tp.immediate_plate(held,target,live,scene,match)['status'],'PASS')
        target.points_m+=np.array([.09,0.,0.])
        self.assertEqual(tp.immediate_plate(held,target,live,scene,match)['status'],'UNKNOWN')

    def test_open_is_not_success(self):
        result=plate_outcome(self.body+[.16,0.,0.],self.floor,np.array([0.,0.,.15]),
            dict(threshold=.8,open_confirmed=True,origin=dict(position_m=[0.,0.,.11])),None)
        self.assertEqual(result['status'],'FAIL')


class ApertureAdmission(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        t=self.t=transport.CheckedTransport()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.move('inspection')
        t.verify('PASS')
        t.move('clearance')
        t.move('transit')
        t.instance('plate')
        with t.store.transaction() as db:
            db.execute("""UPDATE native_operations SET body=json_set(body,
                '$.result.operation_plan.plate_destination',json('true'),
                '$.result.operation_plan.retreat',json(?)) WHERE id='plan'""",
                (json.dumps(transport.waypoint(.25,.09)),))
        t.store.acquire(t.owner,'runner',120)
        self.owner=t.k.acbs.agent.owner(t.store.read(t.owner),'dag_node','opening','opening')
        self.calls=[]
        self.s=t.k.scheduler
        self.addAsyncCleanup(self.s.shutdown)
        self.s.permissions=Permissions(True,False)
        async def device(**params):
            self.calls.append(params)
            return dict(opening=.995,target_opening=1.,target_reached=True,command_completed=True,
                        simulated=True,backend='ladder',stable=True,acquired_at=time.time(),steps_used=5)
        cap=builtin('robot.set_gripper',('robot.arm',),device,simulated=True)
        t.k.catalog.capabilities[cap.name]=replace(cap,metadata=t.gripper.metadata)
        t.k.config.vision['geometry_python']=sys.executable
        self.samples={'members':[{'instance_id':'item1'}]}

    async def opening(self,allowed=True):
        async def measure(python,store,params):
            self.assertEqual(params['operation'],'plate_overlap')
            return dict(status='PASS' if allowed else 'UNKNOWN',reason='area',
                        plate_check=dict(area_ok=allowed,threshold=.8,overlap=.8 if allowed else .79))
        with patch.object(self.t.w,'_payload_input',return_value=self.samples), \
             patch('agentic.kernel.services.physical_evidence.cpu_geometry',side_effect=measure):
            key=self.s.submit(self.t.owner,'robot.set_gripper',dict(opening=1.,settle_steps=3),
                              owner=self.owner,source_node='opening',timeout=10)
            await asyncio.wait_for(self.s.events[key].wait(),3)
            return self.s.operations[key]

    def require_set_down(self):
        with self.t.store.transaction() as db:
            db.execute("""UPDATE native_operations SET body=json_set(body,
                '$.result.operation_plan.place_on_support',json('true')) WHERE id='plan'""")

    async def test_set_down_does_not_allow_high_open(self):
        self.require_set_down()
        result=await self.opening()
        self.assertNotEqual(result.state,'succeeded')
        self.assertIn('set-down',str(result.error))
        self.assertEqual(self.calls,[])

    async def test_set_down_allows_checked_descent_then_open(self):
        self.require_set_down()
        self.t.move('release')
        self.t.instance('plate')
        result=await self.opening()
        self.assertEqual(result.state,'succeeded',result.error)
        self.assertEqual(len(self.calls),1)
        self.assertAlmostEqual(result.result['plate_retreat']['position_m'][2],.09)

    async def test_set_down_requires_measured_arrival(self):
        self.require_set_down()
        self.t.move('release',actual=.082)
        self.t.instance('plate')
        result=await self.opening()
        self.assertNotEqual(result.state,'succeeded')
        self.assertEqual(self.calls,[])

    async def test_single_device_open_and_real_effect_path(self):
        result=await self.opening()
        self.assertEqual(result.state,'succeeded',result.error)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(result.result['release_scope'],'cleared')
        CONTRACTS['robot.set_gripper'].output(result.result)
        self.assertAlmostEqual(result.result['plate_retreat']['position_m'][2],.12)
        self.assertIsNone(self.t.monitor())
        self.assertEqual(self.t.store.read(self.t.owner)['spent']['model_calls'],0)
        self.assertEqual([o.capability for o in self.s.operations.values()],['robot.set_gripper'])

    async def test_reoriented_target_at_checked_transit_only(self):
        t=self.t
        rel=t.monitor()
        rel.update(status='UNKNOWN',monitor_status='OCCLUDED',last_positive_step=t.step-1)
        item=t.instance('item')
        obj=t.w._current('item')
        obj.update(status='observed',track_id=0,resource_handle='live')
        t.w.measurement=lambda key:dict(item,resource_handle='live',raw_object_id='item')
        history=t.k.acbs.agent.history(t.owner)
        route=t.w._active_route(rel,history)
        def check():
            return t.w._reached_plate_transit(rel,route,history)
        self.assertEqual(check()['tcp'],t.w.robot['tcp_position_m'])
        self.assertFalse(check()['require_live_overlap'])
        rel['last_positive_step']=None
        self.assertTrue(check()['require_live_overlap'])
        rel['last_positive_step']=t.step-1
        receipt=next(o['result'] for o in history if o['id']=='transit')
        receipt['target_reached']=False
        self.assertIsNone(check())
        receipt['target_reached']=True
        receipt['target_position_m']=[.12,0,.15]
        self.assertIsNone(check())
        receipt['target_position_m']=route['transit']['position_m']
        for reason in ('LOST','SUSPECTED_LOSS'):
            rel['monitor_status']=reason
            self.assertIsNone(check())
        rel['monitor_status']='OCCLUDED'
        obj['status']='identity_uncertain'
        self.assertIsNone(check())
        obj['status']='observed'
        t.w.measurement=lambda key:None
        obj.update(session_id=t.w.session_id,geometry_error='missing_surface',mask_ref='live-mask')
        t.w.registry[t.w.episode,t.w.session_id,0]=obj['object_id']
        self.assertIsNone(check())
        rel.update(status='PASS')
        self.assertIsNone(check()['instance'])
        obj.update(visible=False)
        self.assertIsNone(check())
        obj.update(visible=True)
        rel.pop('last_positive_step')
        self.assertIsNone(check())

    async def test_occluded_while_settling_over_plate_keeps_same_grip(self):
        t=self.t
        rel=t.monitor()
        rel.update(status='PASS',monitor_status='OCCLUDED',last_positive_step=t.step-1)
        t.instance('item')
        obj=t.w._current('item')
        obj.update(status='not_visible',visible=False,track_id=0,session_id=t.w.session_id,last_seen_step=t.step-1)
        t.w.registry[t.w.episode,t.w.session_id,0]=obj['object_id']
        history=t.k.acbs.agent.history(t.owner)
        route=t.w._active_route(rel,history)
        t.w.frames[t.step-1]=dict(t.w.robot,step=t.step-1,gripper_opening=.47)
        t.w.robot['gripper_opening']=.47
        def check():
            return t.w._reached_plate_transit(rel,route,history)
        self.assertIsNone(check()['instance'])
        rel['status']='UNKNOWN'
        self.assertIsNone(check()['instance'])
        obj['last_seen_step']=t.step
        self.assertIsNone(check()['instance'])
        obj['last_seen_step']=t.step-2
        self.assertIsNone(check())
        obj['last_seen_step']=t.step-1
        t.w.robot['gripper_opening']=0.
        self.assertIsNone(check())
        t.w.robot['gripper_opening']=.47
        t.w.frames[t.step-1]['operation_id']='earlier'
        self.assertIsNone(check())

    async def test_duplicate_never_dispatches_twice(self):
        first=await self.opening()
        second=await self.opening()
        self.assertEqual(first.state,'succeeded',first.error)
        self.assertEqual(second.state,'failed')
        self.assertEqual(len(self.calls),1)

    async def test_below_threshold_keeps_closed(self):
        result=await self.opening(False)
        self.assertEqual(result.state,'failed')
        self.assertEqual(result.error['code'],'pose_precondition',result.error)
        self.assertEqual(len(self.calls),0)
        self.assertIsNotNone(self.t.monitor())
