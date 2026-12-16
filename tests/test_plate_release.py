"""Area, contact exceptions, path rejection and one-exposure release authorization."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

import test_unknown_transport as transport
from agentic.sdk.errors import AgenticError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
import transfer_planning as planning
from instance_geometry import plate_outcome, settled_on_plate
from observed_collision import ObservedCollision
sys.path.pop(0)


def grid(x,y,z=0.):
    a,b=np.meshgrid(x,y)
    return np.column_stack([a.ravel()*.001,b.ravel()*.001,np.full(a.size,z)])


class PlateArea(unittest.TestCase):
    def setUp(self):
        self.floor=grid(range(-30,31),range(-30,31))
        self.body=grid(range(-9,11),range(-4,6))
        self.receipt=dict(threshold=.8,origin=dict(position_m=[0.,0.,.03]),open_confirmed=True)

    def test_eighty_exactly(self):
        self.assertTrue(planning.area_admitted(80,100,.8))
        area,_,_=planning.plate_projection(self.floor,self.body+[.024,0,0],.8)
        self.assertEqual(area['overlap'],.8)
        self.assertTrue(area['area_ok'])

    def test_straddling_boundary(self):
        self.assertFalse(planning.area_admitted(79999999,100000000,.8))
        self.assertTrue(planning.area_admitted(80000001,100000000,.8))
        self.assertFalse(planning.area_admitted(80,100,.81))
        with self.assertRaises(ValueError):planning.area_admitted(0,0,.8)

    def test_high_overlap_opens(self):
        area,_,shift=planning.plate_projection(self.floor,self.body,.8)
        self.assertEqual(area['overlap'],1.)
        self.assertEqual(planning._plate_action(dict(area,clearance_m=.008,safe_gap_m=.012),shift,[]),'open')

    def test_one_planar_correction_only(self):
        area,_,shift=planning.plate_projection(self.floor,self.body+[.025,0,0],.8)
        self.assertEqual(area['overlap'],.75)
        np.testing.assert_allclose(shift,[-.001,0,0],atol=1e-9)
        self.assertEqual(planning._plate_action(area,shift,[]),'adjust')
        self.assertEqual(planning._plate_action(area,shift,['adjust']),'outside_release_area')

    def test_center_is_not_an_area(self):
        large=grid(range(-80,81),range(-10,11))
        self.assertFalse(planning.plate_projection(self.floor,large,.8)[0]['area_ok'])

    def test_head_and_handle_account_for_different_areas(self):
        handle=grid(range(-20,20),range(-2,3))
        head=grid(range(20,48),range(-9,10))
        self.assertTrue(planning.plate_projection(self.floor,handle,.8)[0]['area_ok'])
        union=np.vstack((handle,head,handle,handle))
        self.assertFalse(planning.plate_projection(self.floor,union,.8)[0]['area_ok'])

    def test_outer_annulus_is_not_floor(self):
        rim=grid(range(31,39),range(-30,31),.009)
        area,support,_=planning.plate_projection(np.vstack((self.floor,rim)),self.body+[.032,0,0],.8)
        self.assertFalse(area['area_ok'])
        self.assertEqual(support[:,2].max(),0.)

    def test_only_contacting_floor_points_are_exempt(self):
        c=ObservedCollision.__new__(ObservedCollision)
        support=planning._PlateContact(self.floor)
        for xyz,expected in [([0,0,0],True),([0,0,.009],False),([0,0,.001],False),([.031,0,0],False)]:
            c.points=np.array([xyz])
            c.tree=cKDTree(c.points)
            bounds=np.array([[-.03,-.01,0],[.03,.01,.02]])
            self.assertEqual(c.payload_clear(np.zeros(3),np.eye(3),bounds,.003,support),expected)
            self.assertFalse(c.payload_clear(np.zeros(3),np.eye(3),bounds,.003))

    def test_only_one_descent(self):
        a=dict(area_ok=True,bottom_gap_m=.024,clearance_m=.024,safe_gap_m=.012,surface_band_m=.001)
        self.assertEqual(planning._plate_action(a,None,[]),'descend')
        self.assertEqual(planning._plate_action(a,None,['descend']),'release_height_unreached')
        self.assertEqual(planning._plate_action(dict(a,bottom_gap_m=-.01),None,[]),'below_support')

    def resting_pair(self,**changes):
        prior=dict(object_id='held',step=12,observation_id='open',center_m=[.02,0.,.02],extent_m=[.05,.02,.02])
        self.receipt.update(at_open=prior,step=12)
        info=dict(prior,step=18,observation_id='withdrawn')
        info.update(changes)
        return settled_on_plate(self.receipt,info,.013,.98,dict(near_floor=25))

    def test_curved_body_stationary_across_withdrawal(self):
        still=self.resting_pair()
        self.assertTrue(still)
        args=(self.body,self.floor,np.array([0.,0.,.055]),self.receipt,.013)
        self.assertEqual(plate_outcome(*args,settled=still)['status'],'PASS')
        self.receipt['open_confirmed']=False
        self.assertNotEqual(plate_outcome(*args,settled=still)['status'],'PASS')

    def test_open_pair_rejects_motion_wrong_object_or_same_frame(self):
        for change in (dict(center_m=[.02,0.,.04]),dict(object_id='different'),
                       dict(step=12),dict(observation_id='open'),dict(extent_m=[.01,.01,.01])):
            self.assertFalse(self.resting_pair(**change))

    def test_static_above_floor_without_contact_does_not_count(self):
        self.resting_pair()
        info=dict(self.receipt['at_open'],step=17,observation_id='withdrawn')
        for overlap,count in ((.99,0),(.2,30)):
            self.assertFalse(settled_on_plate(self.receipt,info,.013,overlap,dict(near_floor=count)))

    def test_actual_support_after_retreat(self):
        observed=plate_outcome(self.body,self.floor,np.array([0.,0.,.05]),self.receipt,0.)
        self.assertEqual(observed['status'],'PASS')
        self.assertTrue(observed['plate_separated'])

    def test_resting_object_can_hide_its_own_plate_pixels(self):
        partial=dict(area_ok=False,overlap=.63,normal=[0.,0.,1.])
        with patch.object(planning,'plate_projection',return_value=(partial,None,None)):
            for z,gap,support,expected in ((.05,0.,True,'PASS'),(.05,0.,False,'FAIL'),
                                           (.03,0.,True,'UNKNOWN'),(.05,None,True,'UNKNOWN')):
                result=plate_outcome(self.body,self.floor,np.array([0.,0.,z]),self.receipt,gap,
                                     observed_support=support)
                self.assertEqual(result['status'],expected)

    def test_open_does_not_prove_support(self):
        for offset,rise,gap in [(.12,.02,None),(0.,0.,0.),(0.,.02,.02)]:
            actual=plate_outcome(self.body+[offset,0.,0.],self.floor,np.array([0.,0.,.03+rise]),self.receipt,gap)
            self.assertNotEqual(actual['status'],'PASS')

    def plan(self,deny=None,dx=0.,height=0.):
        tip=np.array([dx,0.,.03+height])
        body=self.body+np.array([dx,0.,height])
        target=NS(points_m=body,center_m=body.mean(0),yaw_rad=0.,extent_m=np.ptp(body,axis=0))
        scene=NS(held_points=np.empty((0,3)),protected=None,plate_conflicts=[],payload_stats={})
        model=NS(urdf='test',current=np.zeros(6),opening_fraction=.25,bounds=(-np.ones(6),np.ones(6)))
        model.solve_rotation=lambda p,r,seed:dict(status='FEASIBLE',joints_rad=[p[2]]*6,
            translation_error_m=0.,rotation_error_rad=0.)
        collision=ObservedCollision.__new__(ObservedCollision)
        collision.points=self.floor
        collision.tree=cKDTree(self.floor)
        collision.removed={}
        collision.meshes={'finger':(np.zeros((1,3)),)}
        m=np.eye(4)
        m[:3,3]=tip
        collision.poses=lambda *_:{'finger':m}
        def clear(q,o):
            return not (deny=='arm' or (deny=='open' and o==.5) or (deny=='retreat' and q[0]>.04))
        collision.arm_clear=clear
        limits=dict(workspace_min_m=[-1.]*3,workspace_max_m=[1.]*3,control_cost={'max_step_m':.04})
        held=dict(grip_operation_id='grip',candidate_id='candidate',start_operation_id='move')
        with patch('observed_collision.ObservedCollision',return_value=collision):
            return planning._plate_plan(held,dict(object_id='item',instance_id='inst',observation_id='frame'),target,
                NS(points_m=self.floor),dict(object_id='plate'),scene,model,dict(proprioception=limits),
                tip,Rotation.identity())

    def test_direct_no_descent_when_already_supported(self):
        p=self.plan()['operation_plan']
        self.assertEqual(p['plate_action'],'open')
        self.assertEqual(p['resume_from'],p['release'])
        self.assertEqual(p['opening_samples'],17)

    def test_correction_is_one_segment(self):
        p=self.plan(dx=.025,height=.01)['operation_plan']
        self.assertEqual(p['plate_action'],'adjust')
        self.assertNotIn('release',p)
        self.assertAlmostEqual(p['transit']['position_m'][0],.024)

    def test_high_pose_moves_only_along_normal(self):
        p=self.plan(height=.025)['operation_plan']
        self.assertEqual(p['plate_action'],'descend')
        np.testing.assert_allclose(p['transit']['position_m'],[0.,0.,.042],atol=1e-8)

    def test_arm_collision_still_blocks(self):
        self.assertEqual(self.plan('arm')['reason'],'arm_collision')

    def test_opening_and_retreat_still_checked(self):
        self.assertEqual(self.plan('open')['reason'],'opening_collision')
        self.assertEqual(self.plan('retreat')['reason'],'arm_collision')


class PlateAdmission(unittest.TestCase):
    def setUp(self):
        t=self.case=transport.CheckedTransport()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.move('inspection')
        t.verify('PASS')
        t.move('clearance')
        t.move('transit')
        s=t.plan['transit']
        self.path=dict(candidate_id='candidate',grip_operation_id='grip',start_operation_id='transit',
            observation_id=t.w.robot['artifact_id'],destination_id='plate',trajectory_check='sampled_urdf_depth',
            plate_check=dict(area_ok=True,overlap=.8,threshold=.8),plate_action='open',plate_destination=True,
            transit=s,release=s,resume_from=s,retreat=transport.waypoint(.25,.12))
        t.record('placed','placement.plan',dict(status='PASS',object_id='item',operation_plan=self.path))

    def test_open_here_without_move_clears_only_grip(self):
        t=self.case
        with patch.object(t.w,'_payload_input',return_value={'step':t.step}):
            t.aperture('release',1.,1.)
        self.assertIsNone(t.monitor())
        ref=t.w.plate_receipt(t.owner,'item','plate')
        self.assertTrue(ref['open_confirmed'])
        self.assertIsNone(t.w.plate_receipt('foreign','item','plate'))
        self.assertNotIn(('item','supported_by','plate'),t.w.relations)

    def test_only_checked_retreat_after_open(self):
        t=self.case
        with patch.object(t.w,'_payload_input',return_value={'step':t.step}):
            t.aperture('release',1.,1.)
        with self.assertRaises(AgenticError):t.aperture('repeat',1.,1.)
        with self.assertRaises(AgenticError):t.move('clearance')
        t.plan['retreat']=self.path['retreat']
        t.move('retreat')
        self.assertIsNone(t.w.pending_plate_retreat(t.owner))

    def test_unconfirmed_geometry_blocks(self):
        t=self.case
        with patch.object(t.w,'_payload_input',return_value=None):
            with self.assertRaises(AgenticError):t.aperture('drop',1.,1.)

    def test_stale_exposure_never_authorizes(self):
        t=self.case
        with patch.object(t.w,'_payload_input',return_value={'step':t.step}):
            t.w.robot['artifact_id']='other'
            self.assertFalse(t.w.permits_segment(t.monitor(),{},release=True))
