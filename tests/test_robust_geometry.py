"""Regressions for registered grasp, tracking, support and recovery capabilities."""
from pathlib import Path
import sys
import unittest

from agentic.kernel.services.physical_evidence import support_reference, unsuccessful_grasps

try:
    import cv2
    import numpy as np
    import scipy
except ImportError:
    np=None


class RecoveryReferences(unittest.TestCase):
    def test_rounded_inspection_uses_the_measured_vertical_and_original_tolerance(self):
        import tempfile
        from types import SimpleNamespace
        from agentic.execution.acb.store import ControlStore
        from agentic.kernel.effects import EffectState
        from agentic.sdk.errors import AgenticError
        with tempfile.TemporaryDirectory() as tmp:
            store=ControlStore(Path(tmp))
            guard=EffectState(store,lambda key:key)
            pose=SimpleNamespace(metadata={'physical_contract':dict(device='arm',role='cartesian',
                                 inspection_axis=2,position_resolution_m=.005)})
            op=SimpleNamespace(task_id='a',id='lift')
            origin=[.2953202149,.0366719961,.0127835446]
            with store.transaction() as db:
                guard.save(db,'arm',dict(owner='a',verified=False,probe_origin=origin,grip_operation='grip'))
            with self.assertRaises(AgenticError):guard.before(op,pose,dict(position_m=[.31,.035,.08]))
            request=dict(position_m=[.29532,.03667,.05])
            guard.before(op,pose,request)
            self.assertEqual(request['position_m'][:2],origin[:2])
            result=dict(position_m=[origin[0],origin[1],.056],target_reached=True)
            guard.after(op,pose,request,result)
            self.assertFalse(result['target_reached'])
            self.assertEqual(result['target_position_m'],[.29532,.03667,.05])
    def test_named_anchor_requires_a_unique_owned_object(self):
        def locate(key,stable):
            return dict(id=key,capability='perception.locate',state='succeeded',
                        result=dict(name='part',instance_id=key,object_id=stable,status='PASS'))
        history=[locate('a','left'),locate('b','left'),locate('c','right')]
        self.assertIsNone(support_reference(history,None,'part'))
        self.assertEqual(support_reference(history[:2],None,'part')['id'],'b')
        self.assertEqual(support_reference(history,'left',None)['id'],'b')
        self.assertEqual(support_reference(history,None,'part','a')['id'],'a')

    def test_only_evidenced_failed_contacts_are_excluded(self):
        pos=[.31,-.06,.02]
        plan=dict(id='p',capability='grasp.plan',state='succeeded',finished_at=1,
                  result=dict(object_id='x',candidates=[dict(position_m=pos,axis_fraction=.3,yaw_rad=.1)]))
        reach=dict(id='m',capability='robot.move_tip',state='succeeded',finished_at=2,
                   result=dict(target_reached=True,position_m=pos))
        close=dict(id='c',capability='robot.set_gripper',started_at=3,result={})
        verdict=dict(id='v',capability='evidence.verify',result=dict(effect='payload_held',status='UNKNOWN',source_operation_ids=['c']))
        history=[plan,reach,close,verdict]
        self.assertEqual(unsuccessful_grasps(history),[])
        verdict['result']['status']='FAIL'
        self.assertEqual(unsuccessful_grasps(history)[0]['object_id'],'x')
        reach['result']['target_reached']=False
        self.assertEqual(unsuccessful_grasps(history),[])


@unittest.skipIf(np is None,'requires the deployed numerical perception environment')
class MeasuredGeometry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.adapters=str(Path(__file__).resolve().parents[1]/'agentic/adapters')
        sys.path.insert(0,cls.adapters)

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(cls.adapters)

    def obj(self,pts):
        from ladder_geometry import Detection,fit_box
        center,extent,yaw=fit_box(pts,0.)
        return Detection('instance',center,extent,yaw,np.max(pts[:,2]),pts)

    def test_support_plane_excludes_occluding_payload(self):
        from instance_geometry import support_surface
        x,y=np.mgrid[-.07:.071:.002,-.07:.071:.002]
        inner=(abs(x)<.019)&(abs(y)<.015)
        support=.009+.04*x
        # Initial segmentation includes the occluding payload in the destination.
        scene=np.stack((x,y,support+.033*inner),axis=-1)
        payload=scene[inner].copy()
        payload[::5,2]-=.032
        dst=self.obj(scene.reshape(-1,3))
        self.assertAlmostEqual(support_surface(self.obj(payload),dst),.001,places=4)
        payload[:,2]+=.025
        self.assertGreater(support_surface(self.obj(payload),dst),.020)
        self.assertIsNone(support_surface(self.obj(payload),self.obj(scene[(x>.025)])))

    def test_transfer_rejects_an_obstacle_above_the_destination(self):
        from instance_geometry import Scene
        from transfer_planning import measured_support
        x,y=np.mgrid[-.03:.031:.002,-.01:.011:.002]
        destination=np.stack([x,y,np.full_like(x,.008)],axis=-1).reshape(-1,3)
        clutter=destination[destination[:,0]<0]+[0,0,.15]
        scene=Scene(np.vstack([destination,clutter]).reshape(1,-1,3))
        sites=np.array([[-.02,0],[.02,0],[.1,0]])
        heights=measured_support(sites,.008,destination,scene)
        self.assertTrue(np.isnan(heights[0]) and np.isnan(heights[2]))
        self.assertAlmostEqual(heights[1],.008)
        self.assertGreater(scene.column_top(sites[:1],.008,np.nan)[0],.15)

    def test_feasible_sections_respect_travel_and_uncertainty(self):
        from ladder_geometry import grasp_sections
        x,theta=np.meshgrid(np.linspace(-.07,.07,61),np.linspace(0,2*np.pi,60,endpoint=False))
        radius=np.where(x<-.025,.050,np.where(x>.021,.019,.007))
        pts=np.column_stack((x.ravel(),(radius*np.cos(theta)).ravel(),(.014+.013*np.sin(theta)).ravel()))
        choices=grasp_sections(self.obj(pts),0,.074,pts)
        self.assertGreater(len(choices),1)
        self.assertTrue(all(c['width_m']+.010<=.074 for c in choices))
        self.assertEqual(choices,sorted(choices,key=lambda c:(-c['score'],c['section_index'])))
        self.assertTrue(all(c['position_m'][2]>=.004 for c in choices))

    def test_pose_selection_requires_same_orientation_at_both_ends(self):
        from ladder_kinematics import WidowXModel
        model=object.__new__(WidowXModel)
        model.solve=lambda xyz,yaw,pitch:dict(status='FEASIBLE' if xyz[0]==0 or pitch<-.01 else 'UNRESOLVED')
        result=model.select([[0,0,0],[1,0,0]],.4)
        self.assertLess(result['pitch_rad'],0)
        self.assertEqual(len(result['kinematics']),2)
        self.assertIsNone(model.select([[1,0,0]],.4,max_pitch=0))

    def test_failed_contact_follows_reidentified_translated_object(self):
        from instance_geometry import rejected_contact
        from types import SimpleNamespace
        obj=SimpleNamespace(extent_m=[.12,.02,.01],yaw_rad=.05)
        old=[dict(object_id='x',position_m=[0,0,.02],width_m=.014,axis_yaw_rad=0.,axis_fraction=.22)]
        choice=dict(position_m=[.05,.02,.02],width_m=.015,axis_fraction=.22)
        self.assertTrue(rejected_contact(choice,obj,'x',old))
        self.assertFalse(rejected_contact(choice,obj,'other',old))
        self.assertFalse(rejected_contact({**choice,'axis_fraction':-.22},obj,'x',old))
        self.assertFalse(rejected_contact({**choice,'width_m':.03},obj,'x',old))

    def test_cross_frame_motion_and_distant_lookalike(self):
        import json
        import tempfile
        from instance_tracking import project_track
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            frame=root/'f0'
            folder=frame/'instance-first'
            folder.mkdir(parents=True)
            (frame/'metadata.json').write_text(json.dumps(dict(frame_id='main',acquired_at=1)))
            mask=np.zeros((96,160),np.uint8)
            mask[38:58,36:65]=255
            cv2.imwrite(str(folder/'mask.png'),mask)
            old=np.full((96,160,3),65,np.uint8)
            old[mask>0]=[25,82,179]
            y,x=np.indices(mask.shape)
            xyz=np.stack((x*.001,y*.001,np.ones_like(x)*.012),axis=-1)
            source=dict(observation_id='f0',instance_id='first',name='part',
                        extent_m=[.027,.018,.008],center_m=[.050,.047,.012])
            args=(dict(frame_id='main',acquired_at=2),lambda p:(old,xyz))
            moved=np.roll(old,4,axis=1)
            region,evidence=project_track(root,source,moved,xyz,*args)
            self.assertTrue(region['bounds'][0]<region['pixel'][0]<region['bounds'][2])
            self.assertLess(evidence['distance_m'],.01)
            far=np.roll(old,78,axis=1)
            with self.assertRaisesRegex(ValueError,'unresolved'):
                project_track(root,source,far,xyz,*args)

    def test_repeated_seed_uses_owned_mask_and_preserves_separate_instances(self):
        import json
        import tempfile
        from instance_geometry import associate_region,write_instance
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);frame='capture';part=root/frame;part.mkdir()
            (part/'metadata.json').write_text(json.dumps(dict(frame_id='main',acquired_at=1)))
            a,b='a'*32,'b'*32
            original=dict(name='part',observation_id=frame,instance_id=a,object_id='stable',
                          mask_ref=f'{frame}/instance-{a}/mask.png',center_m=[0,0,.01],extent_m=[.03,.02,.02],yaw_rad=0.)
            mask=np.zeros((80,150),np.uint8);mask[20:40,20:52]=255
            for key in (a,b):(part/('instance-'+key)).mkdir()
            cv2.imwrite(str(root/original['mask_ref']),mask)
            np.save(part/('instance-'+a)/'points.npy',np.array([[.01,.01,.02],[.01,.015,.02]]))
            write_instance(root,original)
            current=dict(original,instance_id=b,object_id='new',mask_ref=f'{frame}/instance-{b}/mask.png',quality={})
            cv2.imwrite(str(root/current['mask_ref']),mask)
            self.assertEqual(associate_region(root,current.copy(),[original],None,None,None)['object_id'],'stable')
            cv2.imwrite(str(root/current['mask_ref']),np.roll(mask,65,axis=1))
            self.assertEqual(associate_region(root,current.copy(),[original],None,None,None)['object_id'],'new')
