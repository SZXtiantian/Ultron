"""Calibrated depth sequences for grip-scoped boundary attribution."""
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np

from agentic.kernel.services.world_state import WorldState

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agentic/adapters'))
from instance_geometry import moving_boundary
import rgbd_evidence
sys.path.pop(0)


class MotionBoundary(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=Path(temp.name)
        self.frames={}
        for step,dx in enumerate((-90,-60,-30,0)):
            f=dict(step=step,artifact_id=str(step),episode_id='ep',camera_id='main',
                   gripper_opening=.3,tcp_orientation_xyzw=[0,0,0,1],tcp_position_m=[dx/1000,0,1])
            self.frames[step]=f
            folder=self.store/str(step)
            folder.mkdir()
            (folder/'metadata.json').write_text(json.dumps(f))
            self.depth(step,dx)
        self.rel=dict(close_step=0,status='PASS',monitor_status='CONSISTENT')
        self.sample=dict(position=[0,0,1],orientation=[0,0,0,1],step=3,episode_id='ep',
                         error_m=.005,reference_steps=[2,1])
        self.edge=np.array([[0.,0.,1.]])
        self.core=np.array([[.003,0.,1.]])
        self.foreign=np.empty((0,3))

    def depth(self,step,dx,*,static=False,missing=False):
        depth=np.full((20,220),2.)
        if missing:depth[:]=np.nan
        else:depth[10,110+dx]=1.
        if static:depth[10,110]=1.
        np.savez(self.store/str(step)/'rgbd.npz',depth_m=depth,base_from_camera=np.eye(4),
                 intrinsics=np.array([[1000.,0.,110],[0.,1000.,10],[0.,0.,1]]))

    def sample_views(self):
        return WorldState._motion_views(SimpleNamespace(frames=self.frames),self.rel,self.sample)

    def hits(self):
        return moving_boundary(self.store,self.sample_views(),self.core,self.edge,self.foreign).tolist()

    def test_co_moving_boundary(self):
        self.assertEqual(self.hits(),[0])
        self.assertNotIn('motion_views',self.sample)

    def test_near_but_disconnected(self):
        self.core[0,0]=.008
        self.assertEqual(self.hits(),[])

    def test_foreign_mask_veto(self):
        self.foreign=self.edge.copy()
        self.assertEqual(self.hits(),[])

    def test_static_during_both_transport_views(self):
        for j,dx in [(1,-60),(2,-30)]:self.depth(j,dx,static=True)
        self.assertEqual(self.hits(),[])

    def test_missing_depth(self):
        self.depth(1,-60,missing=True)
        self.assertEqual(self.hits(),[])

    def test_moving_in_only_one_view(self):
        self.depth(2,12)
        self.assertEqual(self.hits(),[])

    def test_stale_archive(self):
        (self.store/'1/metadata.json').write_text('{}')
        self.assertEqual(self.hits(),[])

    def test_same_grip_and_camera_required(self):
        for key,value in [('episode_id','other'),('camera_id','alt'),('gripper_opening',1.)]:
            old=self.frames[1][key]
            self.frames[1][key]=value
            self.assertIs(self.sample_views(),self.sample)
            self.frames[1][key]=old
        self.rel['close_step']=1
        self.assertIs(self.sample_views(),self.sample)

    def test_unconfirmed_or_released(self):
        for status in ['UNKNOWN','FAIL','RELEASED']:
            self.rel['status']=status
            self.assertIs(self.sample_views(),self.sample)
