"""Grip-local physical attribution with calibrated synthetic depth and real SWS selection logic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import sys
import unittest

import numpy as np

import test_unknown_transport as checked
from agentic.kernel.services.world_state import WorldState

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
from instance_geometry import payload_scene, repeated_grip_returns
sys.path.pop(0)


class SwitchedTrack(unittest.TestCase):
    def lift_views(self,stationary=False,bad_step=False):
        from instance_geometry import lifted_surface
        from scipy.spatial.transform import Rotation
        r=Rotation.identity()
        src=np.array([[i*.001,j*.001,.01] for i in range(12) for j in range(10)])
        tcp=np.array([0.,0.,.075])
        held=src+tcp
        views=[]
        depths={}
        with TemporaryDirectory() as d:
            store=Path(d)
            for step,height in [(0,0.),(3,.045),(2,.02)]:
                pose=[0,0,height]
                folder=store/str(step)
                folder.mkdir()
                info=dict(step=0 if bad_step else step,episode_id='ep')
                (folder/'metadata.json').write_text(json.dumps(info))
                data=src+pose
                if stationary and not step:data=np.vstack([data,held])
                depths[folder]=data.reshape(-1,1,3)
                if step:views.append(dict(frame=str(step),step=step,position=pose,orientation=r.as_quat()))
            bind=dict(position=[0,0,0],orientation=r.as_quat(),opening=.3,
                      resolution=.005,views=views,close_step=1)
            args=dict(lift_depth=bind,object_frame='0',episode='ep',step=4)
            groups={'first':held[:60],'mixed':np.vstack([held[60:],src,held+[.06,0,0]])}
            return lifted_surface(store,args,lambda f:(None,depths[f]),groups,src,tcp,r)

    def test_lifted_surface_across_labels_keeps_other_points(self):
        own=self.lift_views()
        self.assertTrue(own['first'].all())
        self.assertTrue(own['mixed'][:60].all())
        self.assertFalse(own['mixed'][60:].any())

    def test_static_scene_vetoes_lift_matches(self):
        self.assertEqual(self.lift_views(stationary=True),{})

    def test_lift_cannot_use_a_mismatched_step(self):
        with self.assertRaisesRegex(ValueError,'stale_grip_sample'):
            self.lift_views(bad_step=True)

    def matches(self,stationary=False,n=20):
        from instance_geometry import carried_returns
        from scipy.spatial.transform import Rotation
        r=Rotation.identity()
        p=np.array([[i*.001,j*.001,.01] for i in range(10) for j in range(10)])
        tcp=np.array([0.,0.,.1])
        actual=p+tcp
        frames=[(actual if stationary else p+[0.,0.,h],np.array([0.,0.,h]),r) for h in (.07,.05)]
        return carried_returns(np.vstack([actual,p[:n],actual[:n]+[.05,0.,0.]]),frames,p,tcp,r,.005)

    def test_relabelled_wrist_surface_does_not_consume_mixed_returns(self):
        matches=self.matches()
        self.assertTrue(matches[:100].all())
        self.assertFalse(matches[100:].any())

    def test_motion_after_split_must_start_at_the_original_grasp(self):
        from instance_geometry import carried_returns
        from scipy.spatial.transform import Rotation
        rot=Rotation.identity()
        tcp=np.array([0.,0.,.075])
        p=np.array([[i*.001,j*.001,.01] for i in range(10) for j in range(10)])
        frames=[(p,np.zeros(3),rot),(p+[0.,0.,.025],np.array([0.,0.,.025]),rot)]
        def evaluate(source):
            return carried_returns(p+tcp,frames,source,tcp,rot,.005,check_close=True)
        self.assertTrue(evaluate(p).all())
        self.assertFalse(evaluate(p+[.05,0.,0.]).any())

    def test_unverified_lift_needs_bound_source_and_two_distinct_views(self):
        w=NS(robot=dict(step=4,gripper_opening=.4,tcp_position_m=[0,0,.075]))
        w.frames={j:dict(tcp_position_m=[0,0,z],tcp_orientation_xyzw=[0,0,0,1],
                         gripper_opening=.4,artifact_id=str(j))
                  for j,z in enumerate((0,.02,.025,.06,.075))}
        w.measurement=lambda key,frame:dict(instance_id=frame,raw_object_id=key)
        rel=dict(close_step=0,subject='target')
        get=lambda:WorldState._carry_views(w,rel,.005)
        self.assertEqual([v['step'] for v in get()],[1,3])
        w.frames[3]['tcp_position_m']=[0,0,.025]
        self.assertIsNone(get())
        w.frames[3]['tcp_position_m']=[0,0,.06]
        w.frames[2]['gripper_opening']=1.
        self.assertIsNone(get())

    def test_unverified_lift_preserves_independent_returns(self):
        from instance_geometry import carried_returns
        from scipy.spatial.transform import Rotation
        r=Rotation.identity()
        p=np.array([[i*.001,j*.001,.01] for i in range(10) for j in range(10)])
        frames=[(p+[0,0,h],np.array([0.,0.,h]),r) for h in (.02,.06)]
        tcp=np.array([0.,0.,.075])
        def select(source):
            return carried_returns(p+tcp,frames,source,tcp,r,.005,source_at_close=(np.zeros(3),r))
        self.assertTrue(select(p).all())
        self.assertFalse(select(p+[.025,0,0]).any())

    def test_clipped_region_needs_contact_and_end_registration(self):
        w=WorldState.__new__(WorldState)
        a=dict(name='item',center_m=[0,0,.02],extent_m=[.10,.025,.03],yaw_rad=0)
        b=dict(a,center_m=[-.015,0,.02],extent_m=[.07,.025,.03],observation_id='now',point_cloud_ref='p')
        cloud=np.array([[i*.001,j*.001,.02] for i in range(-50,51) for j in range(-10,11)])
        shown=cloud[cloud[:,0]<.02]
        w._array=lambda frame,_:cloud if frame=='before' else shown
        check=lambda:w._contact_patch_matches(NS(artifact='before',cloud='ref'),a,b,[-.02,0,0],.005)
        self.assertTrue(check())
        b['center_m'][0]=0
        self.assertFalse(check())
        b['center_m'][0]=-.015
        shown=shown[shown[:,0]>.005]
        self.assertFalse(check())

    def test_settling_while_lifting_requires_new_label_and_stable_end(self):
        w=WorldState.__new__(WorldState)
        w.frames={i:dict(step=i,operation_id='lift',gripper_opening=x,tcp_position_m=[0,0,.025*i],
                         tcp_orientation_xyzw=[0,0,0,1],artifact_id=str(i))
                  for i,x in enumerate((.7,.6,.42,.4))}
        w.robot=w.frames[3]
        w.measurement=lambda key,frame:dict(instance_id=frame,raw_object_id=key)
        rel=dict(close_step=0,subject='target',lift_operation='lift')
        self.assertIsNone(w._carry_views(rel,.005))
        self.assertTrue(w._carry_views(rel,.005,'part'))
        w.frames[2]['gripper_opening']=.6
        self.assertIsNone(w._carry_views(rel,.005,'part'))

    def test_sample_cannot_cross_grips_or_an_intervening_command(self):
        w=WorldState.__new__(WorldState)
        w.frames={i:dict(step=i,operation_id='move',gripper_opening=.42,artifact_id=str(i)) for i in range(4)}
        w.robot=w.frames[3]
        rel=dict(close_step=0,grip_operation_id='a',carry_sample=dict(step=1,frame='1',instances=['id'],grip='a'))
        self.assertEqual(w._carry_anchor(rel),1)
        self.assertIsNone(w._carry_anchor(dict(rel,grip_operation_id='b')))
        w.frames[2]['operation_id']='other'
        self.assertIsNone(w._carry_anchor(rel))

    def test_two_labels_require_same_depth_and_co_motion_at_jaws(self):
        from instance_geometry import overlapping_returns
        from scipy.spatial.transform import Rotation
        r=Rotation.identity()
        p=np.array([[i*.001,j*.001,.01] for i in range(10) for j in range(10)])
        tcp=np.array([0.,0.,.075])
        live=np.vstack([p+tcp,p+tcp+[.06,0,0]])
        frames=[(live-tcp+[0,0,h],np.array([0.,0.,h]),r) for h in (.03,.075)]
        def select(points):
            return overlapping_returns(live,points,frames,p,tcp,r,.005,.4)
        self.assertTrue(select(live)[:100].all())
        self.assertFalse(select(live)[100:].any())
        self.assertFalse(select(live+.0003).any())
        frames[0]=(live,frames[0][1],r)
        self.assertFalse(select(live).any())

    def test_flat_item_uses_shorter_lever_only_inside_quality_spread(self):
        from transfer_planning import balanced_plate_contact
        def chosen(h,quality):
            paths=[dict(plate_destination=True,candidate_index=i,contact=dict(position_m=[x,0.,0.]))
                   for i,x in enumerate([.05,.01])]
            candidates=[dict(reliability_score=.5,robustness=dict(quality_samples=[.4,.6])),
                        dict(reliability_score=quality)]
            balanced_plate_contact(paths,candidates,NS(center_m=[0.,0.,0.],extent_m=[.13,.03,h]))
            return paths[0]['candidate_index']
        self.assertEqual(chosen(.02,.45),1)
        self.assertEqual(chosen(.02,.30),0)
        self.assertEqual(chosen(.04,.45),0)

    def test_prefer_bent_elbow_when_leaving_the_plate(self):
        from transfer_routes import extended_exit
        elbow=np.eye(4)
        elbow[:3,3]=[.04975,0,.25]
        model=NS(origins=[None,None,elbow])
        test=lambda stage,q:extended_exit(model,[dict(stage=stage,current_joints_rad=[0,0,q])])
        self.assertTrue(test('retreat',-1.374))
        self.assertFalse(test('retreat',-.90))
        self.assertFalse(test('approach',-1.374))

    def test_majority_unrelated_surface_is_left_external(self):
        self.assertFalse(self.matches(n=100).any())

    def test_same_label_on_fixed_surface_is_not_a_payload(self):
        self.assertFalse(self.matches(stationary=True).any())


class PayloadTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        w=self.w=WorldState.__new__(WorldState)
        w.root=Path(tmp.name)
        w.reset(None)
        w.episode='e'
        w.session_id='s'
        w._grip_fence['owner']='g'
        w.kernel=NS(catalog=NS(get=lambda _:NS(metadata={'physical_contract':{'position_resolution_m':.005}})))
        self.store=w.root/'var/data/photos'
        self.rel=dict(episode_id='e',owner_acb='owner',grip_operation_id='g',subject='a',
                      source_handle='src',candidate='c',plan_operation='plan',initial_verification_id='pass',
                      status='PASS',monitor_status='CONSISTENT',close_step=0,anchor_step=1)
        w.bindings['g']=dict(owner_acb='owner',handle='src',candidate='c',plan_operation='plan')
        self.intr=np.array([[500.,0,100],[0,500.,50],[0,0,1]])
        self.cam=np.diag([1.,-1.,-1.,1.])
        self.cam[2,3]=.6
        self.grid=np.indices((6,6)).reshape(2,-1).T*.001+[.0,-.003]
        for s,x in enumerate([-.075,-.050,-.025,.0]):
            f=dict(episode_id='e',artifact_id=str(s),step=s,camera_id='rgb',tcp_position_m=[x,0,.1],
                   tcp_orientation_xyzw=[0,0,0,1],gripper_opening=.3)
            w.frames[s]=f
            folder=self.store/str(s)
            folder.mkdir(parents=True)
            depth=np.full((100,200),.6)
            depth[45:55,98+round(1000*x):116+round(1000*x)]=.5
            np.savez(folder/'rgbd.npz',depth_m=depth,base_from_camera=self.cam,intrinsics=self.intr)
        w.robot=w.frames[3]
        w.latest_device_step=w.latest_perception_step=3
        self.core=self.item(3,'a',0)
        self.part=self.item(3,'b',.008)
        w.objects['b']=self.item(2,'b',.008)
        w.resources['src']=NS(episode='e',artifact='0',instance='a'*31+'0',producer_object='a',cloud=self.item(0,'a',0)['instance']['point_cloud_ref'])

    def item(self,s,name,dx,extra=()):
        w=self.w
        xx=self.grid+[dx+w.frames[s]['tcp_position_m'][0],0]
        points=np.column_stack((xx,np.full(len(xx),.1)))
        if len(extra):points=np.vstack((points,extra))
        iid=(name*31)+str(s)
        folder=self.store/str(s)/('instance-'+iid)
        folder.mkdir(exist_ok=True)
        ref=folder/'points.npy'
        np.save(ref,points)
        i=dict(object_id=name,instance_id=iid,observation_id=str(s),step=s,frame_id='base',name='object',
               support_z_m=0.,center_m=points.mean(0).tolist(),extent_m=[.02,.01,.01],yaw_rad=0.,
               point_cloud_ref=ref.relative_to(self.store).as_posix())
        (folder/'instance.json').write_text(json.dumps(i))
        w.resources[iid]=NS(episode='e',session_id='s',artifact=str(s),instance=iid,producer_object=name)
        return dict(object_id=name,track_id=ord(name),status='observed',visible=True,category='object',
                    session_id='s',artifact_id=str(s),instance=i,first_seen_step=1,last_seen_step=s,resource_handle=iid)

    def sample(self):
        return self.w._payload_geometry(self.rel,self.w.robot,[self.core,self.part],self.core)

    def lifted(self):
        rel=dict(self.rel,predicate='held_by',status='UNKNOWN',monitor_status='OCCLUDED',
                 lift_operation='lift')
        for field in ('initial_verification_id','anchor_step'):
            rel.pop(field)
        sample=self.w._retention_sample(rel,3,[self.core,self.part])
        self.w.relations['a','held_by','gripper']=sample
        return sample

    def test_edge_crossing_needs_earlier_free_space_and_contact_depth(self):
        def change(step,region,val):
            file=self.store/str(step)/'rgbd.npz'
            with np.load(file) as data:depth=data['depth_m']
            depth[region]=val
            np.savez(file,depth_m=depth,base_from_camera=self.cam,intrinsics=self.intr)
        # The leading edge occupies the same image ray one step earlier.
        area=np.s_[45:55,100:101]
        change(2,area,.5)
        self.assertEqual(self.sample()['members'][0]['count'],36)
        change(1,area,.5)
        self.assertEqual(self.sample()['members'][0]['count'],30)
        change(1,area,.6)
        change(0,np.s_[:,:],.6)
        self.assertEqual(self.sample()['members'][0]['count'],30)

    def test_settled_turn_requires_current_grip_and_independent_views(self):
        w=self.w
        self.rel.update(payload_reoriented=True,lift_operation='lift',last_positive_step=2)
        w.resources['src'].step=-1
        w.frames[-1]=dict(w.frames[0],step=-1)
        w.frames[1].update(operation_id='lift')
        w.frames[2].update(operation_id='carry',tcp_position_m=[-.014,0,.1])
        w.frames[3].update(operation_id='carry')
        # The ordinary two long-baseline samples include a pre-turn pose.
        np.savez(self.store/'0'/'rgbd.npz',depth_m=np.full((100,200),.6),
                 base_from_camera=self.cam,intrinsics=self.intr)
        items={str(k):dict(self.item(k,'a',0)['instance'],raw_object_id='a') for k in (1,2)}
        w.measurement=lambda oid,frame:items.get(frame)
        result=self.sample()
        self.assertEqual(result['reference_steps'],[2,1])
        self.assertEqual(result['members'][0]['count'],36)
        items['1']['raw_object_id']='other'
        self.assertIsNone(self.sample())
        items['1']['raw_object_id']='a'
        w.frames[2]['operation_id']='other'
        self.assertIsNone(self.sample())
        w.frames[2].update(operation_id='carry',gripper_opening=1.)
        self.assertIsNone(self.sample())

    def test_co_motion_before_semantic_pass(self):
        sample=self.lifted()
        self.assertEqual(sample['status'],'UNKNOWN')
        self.assertTrue(self.w.plate_hold(sample))
        self.assertEqual(len(sample['payload']['members']),2)
        assess=self.w.grip_assessment
        self.assertEqual(assess('owner','g','a','src','3')[0],'PASS')
        for ref in [('other','g','a','src','3'),('owner','g','a','src','2'),
                    ('owner','other','a','src','3'),('owner','g','a','foreign','3')]:
            self.assertEqual(assess(*ref)[0],'UNKNOWN')

    def test_missing_geometry_is_inconclusive_and_cannot_open(self):
        self.core['visible']=False
        sample=self.lifted()
        self.assertTrue(self.w._carrying(sample))
        self.assertFalse(self.w.plate_hold(sample))
        self.assertEqual(self.w.grip_assessment('owner','g','a','src','3')[0],'UNKNOWN')

    def test_reset_requires_loss_and_persistent_closure(self):
        sample=self.lifted()
        for f in self.w.frames.values():f['gripper_opening']=.0001
        safe=lambda:self.w.empty_for_reset('owner','g')
        self.assertFalse(safe())
        sample.update(status='FAIL',monitor_status='LOST',reason='grasp_failed',separation_confirmed=True)
        self.assertTrue(safe())
        self.assertEqual(self.w.grip_assessment('owner','g','a','src','3')[0],'FAIL')
        self.w.frames[2]['gripper_opening']=.3
        self.assertFalse(safe())
        self.w.frames[2]['gripper_opening']=.0001
        sample.update(reason='wrong_object_grasped')
        self.assertFalse(safe())

    def test_motion_attribution_keeps_distinct_tracks(self):
        sample=self.sample()
        self.assertEqual([v['count'] for v in sample['members']],[36,36])
        self.assertFalse(self.w.object_aliases)
        self.assertEqual(self.w._payload_input(dict(self.rel,payload=sample)),sample)

    def test_preexisting_identical_object_stays_external(self):
        self.part['first_seen_step']=0
        self.assertEqual(len(self.sample()['members']),1)

    def test_static_support_contradicts_motion(self):
        for k in [1,2]:
            path=self.store/str(k)/'rgbd.npz'
            with np.load(path) as d: z=d['depth_m']
            z[45:55,108:115]=.5
            np.savez(path,depth_m=z,base_from_camera=self.cam,intrinsics=self.intr)
        self.assertEqual(len(self.sample()['members']),1)

    def test_small_drift_is_not_a_baseline(self):
        for i in range(3):self.w.frames[i]['tcp_position_m']=[-.001*i,0,.1]
        self.assertIsNone(self.sample())

    def test_independent_motion_or_identity_conflict(self):
        self.part['status']='identity_uncertain'
        self.assertEqual(len(self.sample()['members']),1)
        self.part['status']='observed'
        self.w.objects['b']=self.item(2,'b',.04)
        self.assertEqual(len(self.sample()['members']),1)

    def test_fk_label_requires_whole_surface_and_never_subtracts_hand(self):
        from scipy.spatial import cKDTree
        from instance_geometry import external_instances
        from unittest.mock import patch
        import observed_collision
        arm=np.array([[.001*i,0.,.3] for i in range(40)])
        hand=arm+[.1,.2,-.2]
        mesh=lambda pts:(pts,None,cKDTree(pts))
        fk=NS(meshes=dict(upper_arm_link=mesh(arm),right_finger_link=mesh(hand)),
              poses=lambda q,o:dict(upper_arm_link=np.eye(4),right_finger_link=np.eye(4)))
        model=NS(current=[],opening_fraction=.5,urdf='robot')
        mix=np.vstack([arm,[.002,.01,.3]])
        with patch.object(observed_collision,'ObservedCollision',return_value=fk):
            outside,links=external_instances(dict(track=arm,other=mix,tool=hand),model)
        self.assertEqual(list(outside),['other','tool'])
        self.assertIs(outside['other'],mix)
        self.assertEqual(links[0]['points'],40)

    def test_merged_target_mask_requires_two_links_and_keeps_unmatched_geometry(self):
        from scipy.spatial import cKDTree
        from instance_geometry import mixed_arm_mask
        from unittest.mock import patch
        import observed_collision
        arm=np.array([[.001*i,0.,.19] for i in range(40)])
        hand=arm+[0.,.02,-.06]
        mesh=lambda pts:(pts,None,cKDTree(pts))
        fk=NS(meshes=dict(wrist_link=mesh(arm),gripper_link=mesh(hand)),
              poses=lambda q,o:dict(wrist_link=np.eye(4),gripper_link=np.eye(4)))
        model=NS(current=[],opening_fraction=.5,urdf='robot')
        outside=hand+[0.,.0031,0.]
        mix=np.vstack([arm,hand,outside])
        with patch.object(observed_collision,'ObservedCollision',return_value=fk),patch.object(
                observed_collision,'robot_meshes',return_value=([],{},set())):
            clean,records=mixed_arm_mask(dict(single=arm,merged=mix),model)
            self.assertEqual([r['points'] for r in records],[80])
            np.testing.assert_array_equal(clean['merged'],outside)
            np.testing.assert_array_equal(clean['single'],arm)
            model.opening_fraction=None
            self.assertEqual(mixed_arm_mask(dict(merged=mix),model)[1],[])

    def test_multi_link_label_retains_foreign_points_and_checks_edge_motion(self):
        from scipy.spatial import cKDTree
        from scipy.spatial.transform import Rotation
        from instance_geometry import wrist_returns
        from unittest.mock import patch
        import observed_collision
        arm=np.array([[.001*i,0.,.19] for i in range(40)])
        hand=arm+[0.,.02,-.06]
        mesh=lambda pts:(pts,None,cKDTree(pts))
        fk=NS(meshes=dict(wrist_link=mesh(arm),gripper_link=mesh(hand)),
              poses=lambda q,o:dict(wrist_link=np.eye(4),gripper_link=np.eye(4)))
        model=NS(current=[],opening_fraction=.5,urdf='robot')
        tip=np.array([0.,0.,.1])
        before=np.array([0.,0.,.04])
        rot=Rotation.identity()
        mix=np.vstack([arm,hand,tip,tip+[.03,0.,0.]])
        def detect(points):
            return wrist_returns(dict(track=points),model,tip[None,:],tip[None,:],(tip,rot),
                                 before[None,:],(before,rot),tip,rot,.005)
        with patch.object(observed_collision,'ObservedCollision',return_value=fk):
            own,edge,_=detect(mix)
            self.assertEqual(len(own),80)
            np.testing.assert_array_equal(np.vstack(edge),tip[None,:])
            self.assertEqual(len(detect(hand)[0]),0)

    def test_disconnected_finger_returns_need_displacement_and_clear_prior_scene(self):
        from scipy.spatial import cKDTree
        from scipy.spatial.transform import Rotation
        from instance_geometry import wrist_returns
        from unittest.mock import patch
        import observed_collision
        fragment=np.array([[.001*i,.03,.13] for i in range(6)])
        table=np.array([[.001*i,.03,.01] for i in range(40)])
        fk=NS(meshes=dict(left_finger_link=(fragment,None,cKDTree(fragment))),
              poses=lambda q,o:dict(left_finger_link=np.eye(4)))
        model=NS(current=[],opening_fraction=.5,urdf='robot')
        tip=np.array([0.,0.,.1])
        rot=Rotation.identity()
        def check(early=fragment-[0.,0.,.05],initial=table,offset=.05,body=table):
            matched,extra,hits=wrist_returns({'other':np.vstack([body,fragment])},model,
                  fragment,fragment,(tip,rot),early,(tip-[0.,0.,offset],rot),tip,rot,.005,
                  depth_views=lambda:(cKDTree(initial),cKDTree(early) if early is not None else None))
            self.assertFalse(extra)
            return len(matched)
        with patch.object(observed_collision,'ObservedCollision',return_value=fk):
            self.assertEqual(check(),6)
            self.assertEqual(check(initial=fragment),0)
            self.assertEqual(check(early=None),0)
            self.assertEqual(check(early=fragment),0)
            self.assertEqual(check(offset=.01,early=fragment-[0.,0.,.01]),0)
            self.assertEqual(check(body=np.vstack([table,fragment[0]+[0.,0.,.005]])),0)

    def test_unloaded_retreat_preserves_mixed_and_measured_components(self):
        import cv2
        from scipy.spatial import cKDTree
        from instance_geometry import retreat_protection
        from unittest.mock import patch
        import observed_collision
        arm=np.array([[.001*i,0.,.3] for i in range(8)])
        xyz=np.zeros((1,12,3))
        xyz[0,:8]=arm
        xyz[0,8]=[.007,.004,.3]
        xyz[0,10:]=arm[6:]
        fk=NS(meshes=dict(upper_arm_link=(arm,None,cKDTree(arm))),
              poses=lambda q,o:dict(upper_arm_link=np.eye(4)))
        model=NS(current=[],opening_fraction=1.,urdf='robot')
        with TemporaryDirectory() as tmp,patch.object(observed_collision,'ObservedCollision',return_value=fk):
            path=Path(tmp)/'instance-body'
            path.mkdir()
            mask=np.full((1,12),255,np.uint8)
            mask[0,[3,6,9]]=0
            cv2.imwrite(str(path/'mask.png'),mask)
            np.save(path/'points.npy',arm[[4]])
            pts,hits=retreat_protection(Path(tmp),xyz,model)
            self.assertEqual(sorted(r['points'] for r in hits),[2,3])
            np.testing.assert_array_equal(pts,xyz[0,[4,5,7,8]])

    def test_only_linked_elevated_exact_duplicate_returns_are_counted(self):
        arm=np.array([[i*.001,0.,.08] for i in range(30)])
        extra=np.vstack([arm,arm+[0.,0.,-.08],arm+[0.,.05,0.],[.01,.0001,.08]])
        live=extra[:-1]
        actual=repeated_grip_returns(extra,live,live,arm-[0,0,.08],arm[0],0.,.005)
        self.assertTrue(actual[:30].all())
        self.assertFalse(actual[30:].any())
        for old in (arm-[0.,0.,.06],arm+[0.,.06,0.]):
            self.assertFalse(repeated_grip_returns(extra,live,old,old,arm[0],0.,.005).any())

    def test_mixed_cloud_neighbour_and_plate_survive(self):
        import cv2
        # One unsupported point in the same voxel as a selected point.
        external=np.array([[.0081,-.002,.093],[.022,0,0]])
        self.part=self.item(3,'b',.008,extra=external)
        cloud=lambda i: self.w._array('3',i['instance']['point_cloud_ref'])
        # Add a close but unassigned background return outside the two masks.
        xyz=np.vstack((cloud(self.core),cloud(self.part),[.00801,-.002,.10005])).reshape(-1,1,3)
        mask=np.zeros(xyz.shape[:2],dtype='uint8')
        mask[37]=255
        folder=self.store/'3'/'instance-plate'
        folder.mkdir()
        cv2.imwrite(str(folder/'mask.png'),mask)
        sample=self.sample()
        self.assertEqual(sample['members'][1]['total'],38)
        body,scene=payload_scene(self.store,'3',xyz,self.w.robot,sample,'g')
        self.assertTrue(scene.exact_obstacles)
        for point in [*external,xyz[37,0],xyz[-1,0]]:
            self.assertTrue((scene.points==point).all(axis=1).any(),point)
        self.assertGreaterEqual(body.points_m[:,0].max(),.013-1.e-7)

    def test_slip_invalidates_old_surface(self):
        s=self.sample()
        s['source_registered']=False
        s['history']=[dict(s,step=2,artifact='2',position=[.1,0,.1],
                        members=[dict(s['members'][1],instance_id='b'*31+'2')])]
        xyz=np.vstack([self.w._array('3',a['instance']['point_cloud_ref']) for a in [self.core,self.part]])
        _,scene=payload_scene(self.store,'3',xyz.reshape(-1,1,3),self.w.robot,s,'g')
        self.assertEqual(scene.payload_stats['historical'],0)

    def test_wrong_primary_and_shifted_contact(self):
        self.core['object_id']='other'
        self.assertIsNone(self.sample())
        self.core['object_id']='a'
        self.item(0,'a',.06)
        self.assertFalse(self.sample()['source_registered'])

    def test_unseen_instance_does_not_gain_membership(self):
        self.w.objects.clear()
        self.assertEqual(len(self.sample()['members']),1)

    def test_scope_and_stale_frame(self):
        s=self.sample()
        for field,value in [('episode_id','other'),('owner_acb','x'),('grip_operation_id','later'),
                            ('subject','wrong'),('artifact','0'),('session_id','late')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.w._payload_input(dict(self.rel,payload=dict(s,**{field:value})))

    def test_loss_or_wrong_grip_cannot_subtract(self):
        s=self.sample()
        for state in ('LOST','OCCLUDED','SUSPECTED_LOSS'):
            with self.assertRaises(ValueError):self.w._payload_input(dict(self.rel,payload=s,monitor_status=state))
        self.w._grip_fence['owner']='other'
        self.assertIsNone(self.sample())

    def test_different_visible_ends_are_not_confirmed_separation(self):
        anchor=self.item(1,'a',.065)
        rel=dict(self.rel,anchor_point_cloud_ref=anchor['instance']['point_cloud_ref'],last_positive_step=2)
        current=self.w._retention_sample(rel,3,[self.core])
        self.assertEqual(current['reason'],'partial_source_surface')
        self.assertEqual(current['monitor_status'],'OCCLUDED')
        self.assertEqual(current['last_positive_step'],2)
        self.assertFalse(current['payload'])
        moved=self.item(3,'a',-.070)
        self.assertEqual(self.w._retention_sample(rel,3,[moved])['reason'],'separated_cloud')

    def partial_view(self):
        # Same measured motion and camera returns, but only the distal end
        # is visible. The TCP is 30 mm from this patch in every frame.
        anchor=self.item(1,'a',0)
        self.rel['anchor_point_cloud_ref']=anchor['instance']['point_cloud_ref']
        for f in self.w.frames.values():
            f['tcp_position_m'][0]-=.030
        return self.w._retention_sample(self.rel,3,[self.core,self.part])

    def test_registered_partial_view_is_plate_only(self):
        live=self.partial_view()
        self.assertIsNone(self.sample())
        self.assertIsNone(live['payload'])
        self.assertIsNone(self.w._payload_input(live))
        projected=self.w._payload_input(live,plate=True)
        self.assertTrue(projected['source_registered'])
        self.assertTrue(projected['projection_only'])
        self.assertGreater(projected['jaw_distance_m'],.0211)
        self.assertEqual(len(projected['members']),2)
        xyz=np.vstack([self.w._array('3',a['instance']['point_cloud_ref'])
                       for a in [self.core,self.part]]).reshape(-1,1,3)
        with self.assertRaisesRegex(ValueError,'payload_binding_mismatch'):
            payload_scene(self.store,'3',xyz,self.w.robot,projected,'g')
        _,scene=payload_scene(self.store,'3',xyz,self.w.robot,projected,'g',plate=True)
        self.assertEqual(scene.payload_stats['live'],72)
        self.assertEqual(scene.payload_stats['historical'],36)

    def test_partial_view_without_source_registration_cannot_open(self):
        self.item(0,'a',.06)
        live=self.partial_view()
        self.assertEqual(live['monitor_status'],'CONSISTENT')
        self.assertIsNone(self.w._payload_input(live,plate=True))

    def test_plate_projection_does_not_survive_lost_or_stale_evidence(self):
        live=self.partial_view()
        self.assertIsNotNone(self.w._payload_input(live,plate=True))
        for key,value in [('monitor_status','LOST'),('grip_operation_id','other'),
                          ('status','FAIL'),('owner_acb','other')]:
            with self.subTest(field=key),self.assertRaises(ValueError):
                self.w._payload_input(dict(live,**{key:value}),plate=True)
        self.w.robot=self.w.frames[4]=dict(self.w.robot,step=4,artifact_id='4')
        self.w.latest_device_step=self.w.latest_perception_step=4
        with self.assertRaises(ValueError):self.w._payload_input(live,plate=True)
        unavailable=self.w._retention_sample(live,4,[])
        self.assertIsNone(self.w._payload_input(unavailable,plate=True))

    def test_release_discards_membership(self):
        r=checked.CheckedTransport()
        r.setUp()
        self.addCleanup(r.doCleanups)
        r.move('inspection')
        r.verify('PASS')
        r.w.retention(r.owner,'grip')['payload']=self.sample()
        r.record('opened','robot.set_gripper',dict(target_opening=1,target_reached=True,command_completed=True))
        self.assertIsNone(r.w.retention(r.owner,'grip'))
        self.assertFalse(any(v.get('payload') for v in r.w.relations.values()))
