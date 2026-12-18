"""Measured floor registration, link identification, and bounded goal reconsideration."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import json
import sys
import unittest
from unittest.mock import patch
import numpy as np
from scipy.spatial import cKDTree
from agentic.execution.harness.autonomous import defer_pick, retry_unplanned
from agentic.kernel.services.physical_evidence import recovery_book

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
import instance_geometry as ig
import ladder_kinematics
import rgbd_evidence
import transfer_planning as tp
sys.path.pop(0)


class OpeningSurface(unittest.TestCase):
    def setUp(self):
        xy=np.indices((101,101)).reshape(2,-1).T-50
        xy=xy[np.linalg.norm(xy,axis=1)<=50]
        self.floor=np.c_[xy*.001,np.zeros(len(xy))]
        self.plate=NS(name='plate',points_m=self.floor[abs(self.floor[:,1])>.012])
        self.args=dict(before='now',_held=dict(plate_overlap=.8),
                       _plate_reference=dict(instance='initial',frame='initial',resolution=.005,
                                            views=[dict(frame='clear',instance='clear')]))

    def choose(self,clear):
        def load(store,frame,key):
            return (NS(points_m=clear) if frame=='clear' else self.plate),{}
        with patch.object(ig,'detection',side_effect=load):
            return ig.opening_surface(None,self.args,self.plate)

    def test_measure_floor_before_looking_at_payload(self):
        surface,key=self.choose(self.floor)
        self.assertEqual(key,'clear')
        self.assertIs(surface,self.floor)
        obj=self.floor[abs(self.floor[:,1])<.005]+[0.,0.,.03]
        self.assertFalse(tp.plate_projection(self.plate.points_m,obj,.8,correction=False)[0]['area_ok'])
        self.assertTrue(tp.plate_projection(surface,obj,.8,correction=False)[0]['area_ok'])
        self.assertFalse(tp.plate_projection(surface,obj+[.09,0.,0.],.8,correction=False)[0]['area_ok'])

    def test_moved_and_raised_reference_excluded(self):
        for diff in ([.015,0,0],[0,0,.015]):
            self.assertEqual(self.choose(self.floor+diff)[1],'initial')

    def test_unregistered_rim_returns_no_reference(self):
        self.plate=NS(name='plate',points_m=self.floor[self.floor[:,0]<0])
        self.assertNotEqual(self.choose(self.floor)[1],'clear')


class RetryPlans(unittest.TestCase):
    def setUp(self):
        self.row=dict(deferred=[])
        self.book=recovery_book(self.row,'episode')
        self.ops=[dict(capability='grasp.plan',kind='query',state='succeeded',
                       result=dict(reason='no_feasible_observed_transfer'))]

    def test_retry_only_once_after_progress(self):
        defer_pick(self.row,'a',self.ops,12)
        self.assertIsNone(retry_unplanned(self.row,['a'],19))
        self.book['completed']['b']={}
        self.assertIsNone(retry_unplanned(self.row,['a'],12))
        self.assertEqual(retry_unplanned(self.row,['a'],20),'a')
        defer_pick(self.row,'a',self.ops,20)
        self.book['completed']['c']={}
        self.assertIsNone(retry_unplanned(json.loads(json.dumps(self.row)),['a'],30))

    def test_never_replay_physical_attempt(self):
        defer_pick(self.row,'a',self.ops+[dict(kind='command',capability='robot.move_tip')],12)
        self.book['completed']['b']={}
        self.assertIsNone(retry_unplanned(self.row,['a'],20))

    def test_blocked_and_done_stay_excluded(self):
        defer_pick(self.row,'a',self.ops,12)
        self.book['completed']['b']={}
        self.assertIsNone(retry_unplanned(self.row,[],20))
        self.book['blocked']['a']='limit'
        self.assertIsNone(retry_unplanned(self.row,['a'],20))


class LinkReturns(unittest.TestCase):
    def hits(self,static=False,missing=False,wrong=False,*,split=False,link='link',
             neighbour=False,duplicate=False,absent=False,partial=False):
        points=np.array([[x*.001,0.,1.] for x in range(25)])
        if partial:points[-1,0]=.034
        def poses(q,opening):
            mat=np.eye(4)
            mat[0,3]=q
            return {link:mat}
        fk=NS(meshes={link:(None,None,cKDTree(points))},poses=poses)
        if neighbour:points=np.vstack([points,[.024,.004,1.]])
        model=NS(urdf='model',current=0.,opening_fraction=.3)
        sample=dict(episode_id='ep',error_m=.005,motion_views=[])
        with TemporaryDirectory() as name:
            folder=Path(name)
            for step in range(1,4):
                x=-40*step
                d=folder/str(step)
                d.mkdir()
                sample['motion_views'].append(dict(step=step,artifact=str(step)))
                meta=dict(step=step,artifact_id=str(step),episode_id='other' if wrong else 'ep',proprioception=x*.001)
                (d/'metadata.json').write_text(json.dumps(meta))
                depth=np.full((8,200),2.)
                depth[4,140+x:165+x]=1.
                if split:
                    if step<=2 or absent:depth[4,140+x:165+x]=2.
                    if partial:depth[4,164+x]=2.
                    if step==3:depth[4,140:165]=.8
                if static:depth[4,140:165]=1.
                if missing:depth[4,140:165]=np.nan
                np.savez(d/'rgbd.npz',depth_m=depth,base_from_camera=np.eye(4),
                         intrinsics=np.array([[1000.,0.,140],[0.,1000.,4],[0.,0.,1]]))
            if duplicate:sample['motion_views'][1]=sample['motion_views'][0]
            with patch.object(ladder_kinematics,'WidowXModel',side_effect=lambda path,q:NS(current=q,opening_fraction=.3)):
                return len(ig.arm_surface_returns(folder,sample,points,model,fk))

    def test_measured_link(self):
        self.assertEqual(self.hits(),25)

    def test_static_contact_preserved(self):
        self.assertEqual(self.hits(static=True),0)

    def test_invalid_free_space_is_not_clear(self):
        self.assertEqual(self.hits(missing=True),0)

    def test_other_episode_preserved(self):
        self.assertEqual(self.hits(wrong=True),0)

    def test_arm_and_background_can_be_visible_in_different_frames(self):
        self.assertEqual(self.hits(split=True,link='upper_arm_link'),25)

    def test_clear_background_alone_never_identifies_a_link(self):
        self.assertEqual(self.hits(split=True,link='upper_arm_link',absent=True),0)

    def test_repeated_background_view_counts_once(self):
        self.assertEqual(self.hits(split=True,link='forearm_link',duplicate=True),0)

    def test_other_mask_touching_link_protected(self):
        self.assertEqual(self.hits(split=True,link='upper_arm_link',neighbour=True),0)

    def test_hand_and_wrist_excluded_from_split_evidence(self):
        for link in ('right_finger_link','wrist_link'):
            self.assertEqual(self.hits(split=True,link=link),0)

    def test_split_views_still_require_valid_free_space(self):
        for flag in ('missing','static','wrong'):
            self.assertEqual(self.hits(split=True,link='upper_arm_link',**{flag:True}),0)

    def test_unconfirmed_surface_point_stays_protected(self):
        self.assertEqual(self.hits(split=True,link='upper_arm_link',partial=True),24)


class CollisionDiagnostics(unittest.TestCase):
    def test_recording_a_single_return_does_not_authorize_motion(self):
        import observed_collision as oc
        check=oc.ObservedCollision.__new__(oc.ObservedCollision)
        points=np.array([[.002,0.,0.]])
        check.tree=cKDTree(points)
        check.points=points
        check.poses=lambda q,opening:{'forearm_link':np.eye(4)}
        vertices=np.array([[0.,0.,0.]])
        check.meshes={'forearm_link':(vertices,np.array([[1.,0.,0.,0.]]),cKDTree(vertices))}
        self.assertFalse(check.arm_clear([],0.))
        check.blocker_audit={}
        self.assertFalse(check.arm_clear([],0.))
        self.assertEqual(check.blocker_audit['point_count'],1)
        self.assertAlmostEqual(check.blocker_audit['median_surface_distance_m'],.002)
