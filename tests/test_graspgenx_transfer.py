"""Grasp ownership, coordinate calibration and feedback regression tests."""
import os
from pathlib import Path
import sys
import unittest

from agentic.kernel.services.physical_evidence import measured_attempt, unsuccessful_grasps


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
