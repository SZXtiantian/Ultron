"""Grasp ownership, coordinate calibration and feedback regression tests."""
import os
from pathlib import Path
import sys
import unittest

from agentic.kernel.services.physical_evidence import measured_attempt, unsuccessful_grasps


class OfflineInference(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux deployment')
    def test_worker_denies_internet_and_retains_local_ipc(self):
        import subprocess
        check=("""
from agentic.adapters.offline_worker import restrict_network
import socket
restrict_network()
with socket.socket(socket.AF_UNIX):pass
for family in (socket.AF_INET,socket.AF_INET6):
    try:socket.socket(family).close()
    except PermissionError:continue
    raise AssertionError("Internet socket available")
""")
        subprocess.run([sys.executable,'-c',check],check=True)


class CommandFeedback(unittest.TestCase):
    def setUp(self):
        self.c=dict(position_m=[.2,.1,.03],approach_m=[.2,.1,.1],candidate_id='c',model_pose=[[1]],
                    axis_fraction=.4,features=[0.,1.,0.,.3],orientation_xyzw=[0,0,0,1],width_m=.015,sample_index=7)
        self.plan=dict(capability='grasp.plan',id='p',state='succeeded',finished_at=1,
                       result=dict(candidates=[self.c],object_id='o',observation_id='b',point_cloud_ref='points',proposals_ref='poses'))
        self.move=dict(capability='robot.move_tip',id='m',started_at=2,finished_at=3,state='succeeded',
                       result=dict(target_reached=True,position_m=self.c['position_m'],orientation_xyzw=[0,0,0,-1]))
        self.grip=dict(capability='robot.set_gripper',id='g',started_at=4,finished_at=5,state='succeeded',
                       result=dict(target_opening=0.,command_completed=True))

    def test_quaternion_sign_is_equivalent_and_contact_owned(self):
        self.assertEqual(measured_attempt([self.plan,self.move,self.grip],'g')['candidate'],'c')
        self.move['result']['orientation_xyzw']=[1,0,0,0]
        self.assertIsNone(measured_attempt([self.plan,self.move,self.grip],'g'))

    def test_recovery_binds_current_target_and_requires_confirmed_failure(self):
        from agentic.kernel.services.physical_evidence import recovery_feedback
        observation=dict(id='s',capability='perception.locate',state='succeeded',finished_at=7,
                         result=dict(status='PASS',instance_id='new',object_id='o'))
        check=dict(id='v',capability='evidence.verify',state='succeeded',started_at=5.5,finished_at=6,
                   result=dict(status='FAIL',effect='payload_held',source_operation_ids=['g']))
        journal=[self.plan,self.move,self.grip,check,observation]
        self.assertEqual(recovery_feedback(journal,'v','new',8)['status'],'PASS')
        self.assertEqual(recovery_feedback(journal,'v','other',8)['status'],'UNKNOWN')
        opened=dict(id='open',kind='command',capability='robot.set_gripper',started_at=6.1,finished_at=6.9,
                    state='succeeded',result=dict(target_reached=True,target_opening=1.))
        self.assertEqual(recovery_feedback(journal+[opened],'v','new',8)['gripper_state'],'observed_open')
        self.assertEqual(recovery_feedback(journal,'v','new',8,7)['reason'],'intervening_foreign_operation')
        for status,reason in [('PASS','keep_holding_and_correct_remaining_path'),('UNKNOWN','supplement_evidence_in_place')]:
            check['result']['status']=status
            self.assertEqual(recovery_feedback(journal,'v','new',8)['reason'],reason)
        journal.append(dict(id='x',kind='command',started_at=7,capability='robot.set_gripper'))
        self.assertEqual(recovery_feedback(journal,'v','new',8)['reason'],'physical_state_changed_after_feedback')

    def test_close_depth_variants_require_a_unique_command_and_measured_arrival(self):
        deeper=dict(self.c,candidate_id='deeper',position_m=[.2,.1,.026])
        self.plan['result']['candidates'].append(deeper)
        fail=dict(capability='evidence.verify',state='succeeded',id='bad',started_at=5.5,finished_at=6.,
                  result=dict(status='FAIL',effect='payload_held',source_operation_ids=['g']))
        journal=[self.plan,self.move,self.grip,fail]
        pose=self.move['result']
        pose['position_m']=[.2,.1,.0264]
        self.assertIsNone(measured_attempt(journal,'g'))
        self.assertFalse(unsuccessful_grasps(journal))
        pose['target_position_m']=deeper['position_m']
        self.assertEqual(measured_attempt(journal,'g')['candidate'],'deeper')
        self.assertEqual(unsuccessful_grasps(journal)[0]['candidate_id'],'deeper')
        pose['target_reached']=False
        self.assertIsNone(measured_attempt(journal,'g'))

    def test_uncertain_motion_never_penalizes_a_candidate(self):
        self.move['result']=dict(target_reached=False,target_position_m=self.c['position_m'],command_completed=False)
        self.assertFalse(unsuccessful_grasps([self.plan,self.move]))
        self.move['result']['command_completed']=True
        self.assertEqual(unsuccessful_grasps([self.plan,self.move])[0]['reason'],'measured_motion_miss')


@unittest.skipUnless(os.environ.get('ULTRON_TEST_WIDOWX_URDF'), 'requires installed LADDER collision meshes')
class HandCalibration(unittest.TestCase):
    def test_actual_gap_and_model_to_flange_round_trip(self):
        import numpy as np
        from types import SimpleNamespace
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
        from graspgenx_hand import WidowXHand,URDF_FROM_MODEL
        from ladder_kinematics import CANONICAL_TO_WIDOWX,transform
        hand=WidowXHand(os.environ['ULTRON_TEST_WIDOWX_URDF'])
        self.assertAlmostEqual(hand.descriptor['extents_open'][0],.052,places=4)
        self.assertAlmostEqual(hand.descriptor['extents_mid'][0],.030,places=4)
        self.assertAlmostEqual(hand.closed_extent[0],.008,places=4)
        offsets=np.array([[-.002,0,0],[.002,0,0],[-.006,0,0],[.006,0,0],[.007,.08,0]])
        observed=hand.observed_jaw_support(offsets+hand.closed_center)
        self.assertEqual((observed['negative_side_points'],observed['positive_side_points']),(1,1))
        ik=SimpleNamespace(tail=transform(np.eye(3),[.093575,0,0]),tip_offset=np.array([.001,0,.016]))
        wrist=transform(np.eye(3),[.21,-.13,.32])
        model_pose=wrist@transform(URDF_FROM_MODEL,[0,0,0])
        tip,rot=hand.tcp(model_pose,ik)
        flange=wrist@ik.tail
        np.testing.assert_allclose(rot,flange[:3,:3]@CANONICAL_TO_WIDOWX.T)
        np.testing.assert_allclose(tip,flange[:3,3]+rot@ik.tip_offset)

    def test_half_turn_preserves_finger_center_and_reuses_existing_pose(self):
        import numpy as np
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
        from graspgenx_hand import WidowXHand
        from graspgenx_ladder import paired_poses
        from scipy.spatial.transform import Rotation
        hand=WidowXHand(os.environ['ULTRON_TEST_WIDOWX_URDF'])
        self.assertLessEqual(hand.symmetry_error_m,.001)
        pose=np.eye(4)
        pose[:3,:3]=Rotation.from_rotvec([.2,-.1,.35]).as_matrix()
        pose[:3,3]=[.25,.1,.12]
        extra,parents,sites=paired_poses(hand,[pose])
        self.assertEqual((parents,sites),([0],[0,0]))
        ctr=np.r_[hand.descriptor['offset_open'],1.]
        np.testing.assert_allclose(extra[0]@ctr,pose@ctr)
        np.testing.assert_allclose(extra[0][:3,:3],pose[:3,:3]@np.diag([-1.,-1.,1.]))
        self.assertEqual(paired_poses(hand,[pose,extra[0]]),([],[],[0,0]))
        hand.symmetry_error_m=.00101
        self.assertEqual(paired_poses(hand,[pose]),([],[],[0]))

    def test_observed_blocker_and_support_survive_broad_phase(self):
        import numpy as np
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
        from graspgenx_hand import WidowXHand
        from graspgenx_ladder import observed_collision
        hand=WidowXHand(os.environ['ULTRON_TEST_WIDOWX_URDF'])
        p=np.eye(4)
        p[2,3]=.5
        v=max(hand.hulls,key=lambda h:len(h[1]))[1]
        center=v.mean(0)+p[:3,3]
        e=np.array([center-[0.,0.,.04],center+[0.,0.,1.]])
        z=e[:,2]
        self.assertEqual(observed_collision(hand,p,(e,z),0.,.075),'observed_obstacle_collision')
        self.assertEqual(observed_collision(hand,p,(e,z),1.,.075),'support_collision')
        self.assertIsNone(observed_collision(hand,p,(e[1:],z[1:]),0.,.075))

    def test_contact_requires_both_sides_of_the_closed_gap(self):
        import numpy as np
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
        from contact_quality import contact_pair
        from graspgenx_hand import WidowXHand
        hand=WidowXHand(os.environ['ULTRON_TEST_WIDOWX_URDF'])
        patch=np.array([[.016,y,z] for y in (-.002,0.,.002) for z in (-.001,.001)])
        points=np.vstack([patch,patch*[-1,1,1]])+hand.descriptor['offset_open']
        normals=np.tile([1.,0.,0.],(len(points),1))
        full=contact_pair(points,normals,np.eye(4),hand)
        self.assertTrue(full['opposed_patch'])
        self.assertAlmostEqual(full['friction_cone_angle_rad'],0.)
        self.assertFalse(contact_pair(points[:6],normals[:6],np.eye(4),hand)['opposed_patch'])

    def test_moved_or_fully_occluded_object_is_not_stationary(self):
        import cv2
        import json
        import numpy as np
        from tempfile import TemporaryDirectory
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
        from instance_tracking import stationary_mask
        with TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'old/instance-i').mkdir(parents=True)
            cv2.imwrite(str(root/'old/instance-i/mask.png'),np.full((20,20),255,np.uint8))
            (root/'old/metadata.json').write_text(json.dumps(dict(acquired_at=1,frame_id='base')))
            cam=np.eye(4)
            cam[2,3]=1.
            np.savez(root/'old/rgbd.npz',base_from_camera=cam)
            rgb=np.zeros((20,20,3),dtype=np.uint8)
            y,x=np.indices((20,20))
            base=np.dstack([x*.002,y*.002,np.full_like(x,.01,dtype=float)])
            def check(data):
                return stationary_mask(root,dict(instance_id='i',observation_id='old',support_z_m=0.),
                    rgb,data,dict(frame_id='base',acquired_at=2),lambda path:(rgb,base),visibility_check=True)
            self.assertIsNotNone(check(base))
            self.assertIsNone(check(base+[.01,0.,0.]))
            self.assertIsNone(check(base+[0.,0.,.05]))


@unittest.skipUnless(os.environ.get('ULTRON_TEST_WIDOWX_URDF'),'deployed geometry environment')
class ContactSearch(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
        import numpy as np
        import contact_quality as cq
        from types import SimpleNamespace
        self.np=np
        self.cq=cq
        self.pose=np.diag([1.,-1.,-1.,1.])
        self.pose[2,3]=.026
        self.hand=SimpleNamespace(descriptor=dict(offset_open=[0.,0.,0.],extents_open=[.05,.024,.04]),
                   hulls=[('finger',np.array([[.026,0,.02]]),None)],closed_extent=np.array([.008,.024,.04]))
        self.cloud=np.array([[x,y,z] for x in [-.009,.009] for y in np.linspace(-.006,.006,7)
                             for z in np.linspace(.007,.021,9)])
        self.reset()

    def reset(self):
        np=self.np
        self.frame=self.cq.ContactFrame(self.hand,self.cloud,np.empty((0,3)),0.,lambda *a,**kw:None,
                         normals=np.tile([1.,0,0],(len(self.cloud),1)),error=.002)
        self.args=(self.hand,self.pose,self.cloud,self.frame.normals,self.frame,0.,.002)

    def search(self):
        return self.cq.refine_depth(*self.args,self.frame.check)

    def test_depth_search_contains_analytic_seed(self):
        self.search()
        p=self.cq.pad_depth(self.hand,self.pose,self.cloud,0,allow_reseat=True)
        self.assertNotEqual(p[2,3],self.pose[2,3])
        self.np.testing.assert_allclose([v['model_pose'] for v in self.frame.audit[:2]],[self.pose,p])

    def test_keep_both_anchors_and_best_distinct_search(self):
        retained=self.search()
        self.assertEqual([r['stage'] for r in retained[:2]],['original','analytic'])
        self.assertEqual(len(retained),3)
        values=[row['Q'] for row in self.frame.audit[2:] if row['valid'] and
                not any(self.np.allclose(row['model_pose'],a['model_pose'],atol=1e-10,rtol=0) for a in retained[:2])]
        self.assertEqual(retained[2]['Q'],max(values))

    def test_contact_requires_both_sides(self):
        self.cloud=self.cloud[self.cloud[:,0]>0]
        self.reset()
        self.assertFalse(self.cq.nominal_contact_quality(*self.args)['valid'])

    def test_shallow_contact_is_not_robust(self):
        deep=self.cq.robust_contact_quality(*self.args)
        self.pose[2,3]=.034
        shallow=self.cq.robust_contact_quality(*self.args)
        self.assertEqual(shallow['contact_valid_samples'],13)
        self.assertLess(shallow['reliability_score'],deep['reliability_score'])

    def test_invalid_perturbations_count_as_zero(self):
        self.pose[2,3]=.022
        row=self.cq.robust_contact_quality(*self.args)
        self.assertLess(row['collision_free_samples'],13)
        q=row['quality_samples']
        self.assertIn(0.,q)
        self.assertAlmostEqual(row['reliability_score'],.7*self.np.quantile(q,.1)+.3*sum(q)/13)

    def test_gravity_lever_horizontal_jaw(self):
        self.cloud=self.np.vstack([self.cloud,self.np.tile([.035,.01,.022],(len(self.cloud)+1,1))])
        self.reset()
        row=self.cq.nominal_contact_quality(*self.args)
        self.assertTrue(row['valid'])
        self.assertLess(row['G'],1.)

    def test_wrist_choice_only_breaks_equivalent_valid_contact_ties(self):
        from transfer_planning import prefer_short_turn
        from scipy.spatial.transform import Rotation
        long=dict(candidate_id='long',contact_site=1,reliability_score=.4,E=.5,orientation_xyzw=[0,0,1,0])
        short=dict(long,candidate_id='short',orientation_xyzw=[0,0,0,1])
        def choose(*items):
            return [i['candidate_id'] for i in prefer_short_turn(list(items),lambda x:x,Rotation.identity())]
        self.assertEqual(choose(long),['long'])
        self.assertEqual(choose(long,dict(short,contact_site=2)),['long','short'])
        self.assertEqual(choose(long,dict(short,reliability_score=.399)),['long','short'])
        self.assertEqual(choose(long,short),['short'])
        self.assertAlmostEqual(short['equivalent_orientation']['wrist_turn_rad'],self.np.pi)

    def test_contact_order_ignores_forecasts(self):
        from transfer_planning import contact_rank_key
        def entry(r,e,conf,identity,steps):
            return dict(reliability_score=r,E=e,model_confidence=conf,candidate_id=identity,
                        estimated_steps=steps,retry_fits_budget=steps<57)
        values=[entry(.6,.2,.1,'e',80),entry(.5,.4,.1,'d',90),
                entry(.5,.3,.9,'a',120),entry(.5,.3,.9,'b',3),entry(.5,.3,.8,'c',1)]
        self.assertEqual(values,sorted(reversed(values),key=contact_rank_key))
        self.assertEqual(contact_rank_key(values[0]),
                         contact_rank_key(dict(values[0],estimated_steps=1,retry_fits_budget=True)))
        self.assertEqual(contact_rank_key({'candidate_id':'x'}),(0.,0.,0.,'x'))

    def inspection_paths(self,lift,ceiling=1.,plate=False):
        from types import SimpleNamespace as NS
        from scipy.spatial.transform import Rotation
        from transfer_routes import refine_paths
        np=self.np
        def point(x,z):
            return dict(position_m=[x,0.,z],orientation_xyzw=[0.,0.,0.,1.],speed_scale=1.)
        path=dict(candidate_index=0,strategy='natural',plate_destination=plate,approach=point(.2,.08),contact=point(.2,.021),
                  inspection=point(.2,.021+lift),transit=point(.3,.06),
                  release=point(.3,.04),retreat=point(.3,.06))
        target=NS(points_m=self.cloud,center_m=self.cloud.mean(0),extent_m=np.ptp(self.cloud,axis=0),yaw_rad=0.)
        model=NS(current=np.zeros(6),bounds=(-np.ones(6),np.ones(6)),
                 solve_rotation=lambda p,r,seed:dict(status='FEASIBLE',joints_rad=[p[2]]*6,
                     translation_error_m=0.,rotation_error_rad=0.))
        obstacle=NS(removed={},arm_clear=lambda q,o:q[0]<=ceiling,payload_clear=lambda *args:True)
        stamp=dict(proprioception=dict(workspace_min_m=[-1.]*3,workspace_max_m=[1.]*3))
        return refine_paths([path],[{}],target,None,model,stamp,dict(max_step_m=.04),
                            np.array([.2,0.,.08]),Rotation.identity(),None,target,obstacle=obstacle)

    def test_plate_checks_the_actual_open_and_retreat_height(self):
        plan,=self.inspection_paths(.075,plate=True)
        self.assertEqual(plan['transit'],plan['release'])
        self.assertAlmostEqual(plan['retreat']['position_m'][2],.116)
        self.assertEqual(plan['opening_samples'],17)
        self.assertEqual(self.inspection_paths(.075,ceiling=.11,plate=True),[])
        ordinary,=self.inspection_paths(.075,ceiling=.11)
        self.assertEqual(ordinary['release']['position_m'][2],.04)

    def test_preserve_original_inspection_lift(self):
        for lift in (.075,.061):
            with self.subTest(lift=lift):
                plan,=self.inspection_paths(lift)
                self.assertEqual(plan['inspection']['position_m'],[.2,0.,.021+lift])
                self.assertGreaterEqual(plan['transit']['position_m'][2],.021+lift)

    def test_blocked_inspection_does_not_fall_back_to_shorter_lift(self):
        self.assertEqual(self.inspection_paths(.075,ceiling=.09),[])

    def test_single_command_interpolation_still_bounded(self):
        from control_cost import interpolation_fits
        q=[0.,0.,0.,1.]
        for remaining in [1,57,200]:
            ctl=dict(max_step_m=.01,remaining_steps=remaining)
            self.assertTrue(interpolation_fits([0.]*3,[.4,0.,0.],q,q,1.,ctl))
            self.assertFalse(interpolation_fits([0.]*3,[.401,0.,0.],q,q,1.,ctl))


class RetryAdmission(unittest.TestCase):
    def test_local_retry_requires_verified_failure(self):
        from agentic.kernel.services.physical_evidence import local_retry_context
        event=dict(id='f',capability='evidence.verify',scope_id='s',app_call='test_scope',
                   state='succeeded',finished_at=3,result=dict(status='UNKNOWN',effect='payload_held'))
        self.assertIsNone(local_retry_context([event],'f',dict(destination_id='d',recovery_from='f'),'s',4))

    def test_qualified_first_failure_is_bound_to_its_audit(self):
        from agentic.kernel.services.physical_evidence import local_retry_context
        ops=[]
        def add(key,cap,result,**params):
            ops.append(dict(id=key,capability=cap,kind='command' if cap.startswith('robot.') else 'query',
                       params=params,scope_id='s',app_call='test_scope',result=result,
                       state='succeeded',started_at=len(ops)+1,finished_at=len(ops)+1.5))
        c=dict(candidate_id='selected',variant_id='v',family_id='one',features=[],sample_index=5,
               position_m=[0,0,.03],orientation_xyzw=[0,0,0,1])
        def locate(frame,obj):
            add(frame+obj,'perception.locate',dict(status='PASS',observation_id=frame,instance_id=frame+obj,
                object_id=obj,center_m=[0,0,.01],extent_m=[.03,.02,.015]))
        for obj in ('a','b'):locate('old',obj)
        add('p','grasp.plan',dict(observation_id='old',object_id='a',point_cloud_ref='pts',proposals_ref='raw',
            candidates=[c],audit_ref='old/path',operation_plan=dict(candidate_id='selected',inspection=dict(position_m=[0,0,.06]))),
            instance_id='olda',destination_id='oldb')
        add('m','robot.move_tip',dict(c,target_reached=True,command_completed=True))
        add('g','robot.set_gripper',dict(command_completed=True,stable=True,target_opening=0.))
        add('i','robot.move_tip',dict(command_completed=True,target_reached=True,target_position_m=[0,0,.06]))
        add('f','evidence.verify',dict(effect='payload_held',status='FAIL',source_operation_ids=['g']))
        add('open','robot.set_gripper',dict(command_completed=True,target_reached=True,target_opening=1.))
        for obj in ('a','b'):
            add('check'+obj,'perception.locate',dict(status='PASS',reason='surface_stationary',
                confirmed_id=obj,reference='old'+obj,current_frame='new'))
            locate('new',obj)
        def binding():
            return local_retry_context(ops,'f',dict(before='new',destination_id='newb',instance_id='newa',
                                                   recovery_from='f'),'s',9)
        self.assertEqual(binding()['previous_candidate_id'],'selected')
        ops[6]['result']['status']='UNKNOWN'
        self.assertIsNone(binding())
        ops[6]['result']['status']='FAIL'
        ops[-1]['result']['center_m'][0]=.005
        self.assertIsNone(binding())

    def test_local_retry_rejects_moved_object(self):
        from agentic.kernel.services.physical_evidence import stationary_centers
        old=dict(center_m=[0,0,0],extent_m=[.040,.012,.015])
        self.assertTrue(stationary_centers(old,dict(center_m=[.002,0,0])))
        self.assertFalse(stationary_centers(old,dict(center_m=[0,.0021,0])))

    def test_receipt_candidate_disambiguation(self):
        from agentic.kernel.services.physical_evidence import _matching_contacts
        options=[dict(position_m=[0,0,z]) for z in (.016,.02047)]
        move=dict(result=dict(target_reached=True,position_m=[0,0,.0199],target_position_m=[0,0,.02047]))
        self.assertEqual(_matching_contacts(options,move),options[1:])
        move['result']['target_reached']=False
        self.assertEqual(_matching_contacts(options,move),[])

    def test_natural_release_occupied_interior(self):
        import numpy as np
        from types import SimpleNamespace as Item
        from transfer_planning import _natural_sites
        rim=np.array([[x,y,.01] for x in (-.06,.06) for y in (-.06,.06)])
        dst=Item(points_m=rim,top_m=.01)
        load=Item(points_m=rim*2,center_m=np.zeros(3),yaw_rad=0.)
        scene=Item(points=np.vstack([rim,[0.,0.,.044]]))
        sites=_natural_sites(dst,load,scene)
        self.assertEqual(len(sites),5)
        self.assertTrue(np.allclose(sites[0][1],[0.,0.]))
        self.assertTrue(all(top==.044 and edge>0 for _,_,top,edge in sites))
        self.assertEqual(_natural_sites(dst,load,Item(points=np.empty((0,3)))),[])

    def test_airborne_release_has_no_support_exception(self):
        import numpy as np
        from types import SimpleNamespace
        from scipy.spatial import cKDTree
        from observed_collision import ObservedCollision
        points=np.array([[.2,0.,.03]])
        scene=SimpleNamespace(points=points,tree=cKDTree(points))
        bounds=(-np.ones(3)*.01,np.ones(3)*.01)
        def free(z,support=None):
            return ObservedCollision.payload_clear(scene,[.2,0.,z],np.eye(3),bounds,.003,support)
        self.assertTrue(free(.04,scene.tree))
        self.assertFalse(free(.04))
        self.assertTrue(free(.055))

    def test_ladder_catalog_excludes_apps(self):
        from types import SimpleNamespace
        from agentic.kernel.services.discovery import Discovery
        kernel=SimpleNamespace(config=SimpleNamespace(robot={'backend':'ladder'}))
        catalog=SimpleNamespace(capabilities={'app.test_scope':object(),'robot.move_tip':object()})
        service=SimpleNamespace(kernel=kernel,catalog=catalog)
        self.assertEqual(Discovery.refresh(service),[])
        self.assertEqual(list(catalog.capabilities),['robot.move_tip'])
