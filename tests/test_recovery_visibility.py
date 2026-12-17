"""Recovery observations only. No physics session, model or robot commands."""
from pathlib import Path
from types import SimpleNamespace as NS
import sys
import unittest
import time

import numpy as np
from scipy.spatial.transform import Rotation
from agentic.kernel.effects import EffectState
from agentic.kernel.services.world_state import WorldState
from agentic.kernel.services.physical_evidence import RECOVERY_LIMITS
from agentic.sdk.errors import AgenticError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
import instance_geometry as geometry
sys.path.pop(0)


class RecoveryVisibility(unittest.TestCase):
    def setUp(self):
        # Asymmetric stepped surface, not a category- or track-specific shape.
        x,y=np.mgrid[-25:26,-12:13]
        keep=(x<4)|(y<-4)
        self.body=np.column_stack((x[keep],y[keep],(x[keep]<-14)*5.))*.002
        self.k=np.array([[500.,0.,100.],[0.,500.,100.],[0.,0.,1.]])
        self.start=self.body+[0.,0.,1.]
        self.turn=Rotation.from_euler('zyx',[37.,-51.,13.],degrees=True)
        self.now=self.turn.apply(self.body)+[.035,-.018,1.04]

    def render(self,points):
        # Independent native pinhole raster, nearest depth wins.
        uv=np.rint(500*points[:,:2]/points[:,2:]+100).astype(int)
        depth=np.full((200,200),np.inf)
        np.minimum.at(depth,(uv[:,1],uv[:,0]),points[:,2])
        return depth,np.isfinite(depth)

    def assess(self,source=None,current=None,hidden=None,edit=None):
        current=self.now if current is None else current
        depth,mask=self.render(current)
        if edit:edit(depth,mask)
        return geometry.recovery_visibility(self.start if source is None else source,
                   current,depth,self.k,np.eye(4),mask,hidden or (lambda pts:False),
                   0.,.005,RECOVERY_LIMITS['visibility'])

    def test_rotation_shrinks_image_but_measured_pose_matches(self):
        self.assertLess(self.render(self.now)[1].sum(),.8*self.render(self.start)[1].sum())
        e=self.assess()
        self.assertEqual(e['status'],'PASS',e)
        fit=Rotation.from_quat(e['rotation_xyzw'])
        self.assertLess((fit.inv()*self.turn).magnitude(),.01)
        self.assertGreaterEqual(e['matched_point_count'],24)

    def test_detached_pose_follows_points_not_wrist_or_grasp_location(self):
        # No current TCP input to the detached registration.
        e=self.assess(current=self.now+[-.08,0.,0.])
        self.assertEqual(e['status'],'PASS',e)
        estimate=Rotation.from_quat(e['rotation_xyzw']).apply(self.start)+e['translation_m']
        np.testing.assert_allclose(estimate,self.now+[-.08,0.,0.],atol=.002)

    def test_arm_silhouette_with_matching_depth_is_still_occluded(self):
        e=self.assess(hidden=lambda pts:pts[:,0]<.03)
        self.assertEqual(e['status'],'UNKNOWN')
        self.assertGreater(e['occlusion_ratio'],0.)
        self.assertLess(e['matched_point_count'],e['valid_points'])

    def test_invalid_calibration_is_unknown(self):
        self.k[1,1]=0
        self.assertEqual(self.assess()['status'],'UNKNOWN')

    def test_four_depth_classes_are_disjoint(self):
        depth=np.array([[.5,.3,0.,.6,.5]])
        mask=np.ones_like(depth,bool)
        projection=(np.arange(5),np.zeros(5,int),np.full(5,.5),None)
        hide=np.array([0,0,0,0,1],bool)
        e=geometry._recovery_depth(projection,depth,mask,hide,.01)
        self.assertEqual((e['matched_point_count'],e['occluded_points'],e['unknown_points'],
                          e['mismatch_points'],e['arm_occluded_points']),(1,2,1,1,1))
        self.assertAlmostEqual(e['projected_coverage'],.8)
        self.assertAlmostEqual(e['depth_inlier_ratio'],.25)
        self.assertAlmostEqual(e['confirmed_fraction'],.2)

    def test_foreground_is_not_a_match(self):
        def edit(depth,mask):depth[mask]-=.03
        e=self.assess(edit=edit)
        self.assertEqual(e['status'],'UNKNOWN')
        self.assertEqual(e['matched_point_count'],0)
        self.assertGreater(e['occlusion_ratio'],.9)

    def test_missing_rays_never_count_as_matches_or_occlusions(self):
        for missing in (0.,np.nan,np.inf):
            e=self.assess(edit=lambda d,m:d.fill(missing))
            self.assertEqual(e['status'],'UNKNOWN')
            self.assertEqual(e['unknown_ratio'],1.)
            self.assertEqual(e['matched_point_count'],0)
            self.assertIsNone(e['depth_inlier_ratio'])
            self.assertEqual(e['occluded_points'],0)

    def test_inconsistent_depth_does_not_mean_loss(self):
        def edit(depth,mask):depth[mask]+=.04
        e=self.assess(edit=edit)
        self.assertEqual(e['status'],'UNKNOWN')
        self.assertGreater(e['mismatch_points'],0)
        self.assertEqual(e['occluded_points'],0)

    def test_reversed_symmetric_body_is_ambiguous(self):
        x,y=np.mgrid[-20:21,-9:10]
        body=np.column_stack((x.ravel()*.002,y.ravel()*.002,np.ones(x.size)))
        e=self.assess(source=body,current=body)
        self.assertEqual(e['status'],'UNKNOWN')
        self.assertEqual(e['pose_confidence'],'ambiguous')

    def test_local_patch_or_line_cannot_establish_full_pose(self):
        for current in (self.now[:18],self.now[:65],np.c_[np.arange(40)*.001,np.zeros(40),np.ones(40)]):
            self.assertEqual(self.assess(current=current)['status'],'UNKNOWN')

    def test_duplicate_depth_rays_and_out_of_view(self):
        pts=np.array([[0,0,1.2],[0,0,1.],[1.,0.,1.]])
        d,m=self.render(pts[:2])
        projected=geometry._recovery_projection(pts,self.k,np.eye(4))
        e=geometry._recovery_depth(projected,d,m,False,.01)
        self.assertEqual((e['projected_points'],e['matched_point_count'],e['unknown_points']),(2,1,1))
        self.assertEqual(e['mask_iou'],1.)
        self.assertEqual(e['projected_coverage'],.5)

    def test_same_name_cannot_bypass_identity_or_time(self):
        source=dict(name='same',frame_id='base',step=2,object_id='item',observation_id='before')
        now=dict(step=8,artifact_id='current')
        live=dict(source,step=8,observation_id='current')
        self.assertTrue(geometry._recovery_identity(source,live,now))
        for patch in [dict(object_id='another'),dict(observation_id='before'),dict(step=2),dict(frame_id='tcp')]:
            self.assertFalse(geometry._recovery_identity(source,dict(live,**patch),now))

    def test_geometry_pass_does_not_authorize_open_or_change_retention(self):
        self.assertEqual(self.assess()['status'],'PASS')
        rel=dict(monitor_status='LOST',status='FAIL',close_step=1,reason='payload_lost')
        world=WorldState.__new__(WorldState)
        world.episode='episode'
        world.latest_device_step=world.latest_perception_step=6
        world.error=world._ended=False
        world._grip_fence={'a':'g'}
        world.frames={i:dict(episode_id='episode',gripper_opening=0.,artifact_id='f') for i in range(3,7)}
        world.robot=world.frames[6]
        world.retention=lambda *args:rel
        active=dict(since=time.time(),ref='failure',stage='resetting',grip='g')
        book=dict(episode='episode',active=active,elapsed=0.,failures={'g':dict(release_blocked=False)})
        row=dict(grasp_recovery=book)
        effects=EffectState.__new__(EffectState)
        effects.world=world
        effects.store=NS(read=lambda *args:row)
        params=dict(opening=1.)
        op=NS(task_id='a',owner=dict(source='local_retreat',reset_ref='failure',
                                     checked_params=params,checked_frame='f'))
        def admit():
            return effects._recovery_admission(None,op,params,dict(grip_operation='g'),dict(role='aperture'))
        world.robot['gripper_opening']=.15
        with self.assertRaisesRegex(AgenticError,'unsafe_reset'):admit()
        world.robot['gripper_opening']=0.
        self.assertTrue(world.empty_for_reset('a','g'))
        rel.update(monitor_status='CONSISTENT',status='PASS')
        with self.assertRaisesRegex(AgenticError,'unsafe_reset'):admit()
        self.assertEqual(rel['status'],'PASS')
