"""Attempt-scoped LADDER transport admission. No hardware or model calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from uuid import uuid4

from agentic.config import Config, initialize
from agentic.kernel.runtime import Kernel
from agentic.kernel.services.world_state import WorldState
from agentic.sdk.errors import AgenticError


def waypoint(x,z):
    return dict(position_m=[x,0.,z],orientation_xyzw=[0.,0.,0.,1.],speed_scale=1.)


def contract(role):
    return NS(metadata=dict(physical_contract=dict(device='ladder',role=role,
                  inspection_axis=2,position_resolution_m=.005)))


class CheckedTransport(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'runtime'
        self.k=Kernel(Config(initialize(self.root)))
        self.e=self.k.effects
        self.w=self.e.world=self.k.world=WorldState(self.k,self.root)
        self.w.reset('scene')
        self.store=self.k.acbs.store
        self.owner=self.store.create('session','request','move item',[],{})['acb_id']
        self.motion=contract('cartesian')
        self.gripper=contract('aperture')
        self.step=0
        self.frame('initial',waypoint(0.,.2))
        item=self.instance('item')
        self.instance('plate')
        self.plan=dict(candidate_id='candidate',observation_id='frame0',destination_id='plate',
                       trajectory_check='sampled_urdf_depth',contact=waypoint(.1,.02),
                       inspection=waypoint(.1,.06),clearance=waypoint(.1,.10),
                       transit=waypoint(.25,.10),release=waypoint(.25,.07))
        self.record('plan','grasp.plan',dict(status='PASS',operation_plan=self.plan,**{
            'candidates':[dict(self.plan['contact'],candidate_id='candidate',features={},sample_index=1)],
            'object_id':'item','observation_id':'frame0','instance_id':item['instance_id'],
            'point_cloud_ref':item['point_cloud_ref'],'proposals_ref':'candidates'}))
        self.move('contact')
        self.aperture('grip',0.,.21)
        self.w._grip_fence[self.owner]='grip'

    def frame(self,operation,pose):
        step=self.step
        frame=dict(step=step,episode_id='scene',timestamp=step,operation_id=operation,
                   artifact_id=f'frame{step}',tcp_position_m=pose['position_m'],
                   tcp_orientation_xyzw=pose['orientation_xyzw'],gripper_opening=.21)
        self.w.frames[step]=frame
        self.w.commit(step,[('robot',None,frame)])
        self.w.latest_device_step=step
        self.w.accept(NS(id='stream'+str(step),state='succeeded',queue_wait_s=0.,finished_at=step,
                         result=dict(status='PASS',episode_id='scene',session_id='stream',step=step,tracks=[])))
        with self.store.transaction() as db:
            db.execute('INSERT INTO native_artifacts VALUES(?,?,?,?)',
                       (frame['artifact_id'],uuid4().hex,self.owner,'{}'))

    def instance(self,name):
        artifact=self.w.robot['artifact_id']
        inst=name+str(self.step)
        folder=Path(artifact)/('instance-'+inst)
        path=self.root/'var/data/photos'/folder
        path.mkdir(parents=True)
        for f in ('mask.png','points.npy'):(path/f).touch()
        item=dict(object_id=name,instance_id=inst,observation_id=artifact,name=name,
                  mask_ref=(folder/'mask.png').as_posix(),point_cloud_ref=(folder/'points.npy').as_posix(),
                  frame_id='base',step=self.step,status='PASS',region={'bounds':[1,1,2,2]})
        (path/'instance.json').write_text(json.dumps(item))
        self.record('locate-'+inst,'perception.locate',item)
        return item

    def record(self,key,name,result):
        op=NS(id=key,capability=name,state='succeeded',result=result,task_id=self.owner,
              kind='command' if name.startswith('robot.') else 'query',started_at=self.step+1.,
              finished_at=self.step+1.1,error=None)
        with self.store.transaction() as db:
            db.execute('INSERT INTO native_operations VALUES(?,?,?)',(key,self.owner,json.dumps(vars(op))))
        self.w.on_operation(op)

    def move(self,name,*,miss=0.,actual=None):
        params=dict(self.plan[name])
        op=NS(task_id=self.owner,id=name)
        self.e.before(op,self.motion,params)
        assert '_reuse_only' not in params
        p=list(params['position_m'])
        p[0]+=miss
        if actual is not None:p[2]=actual
        self.step+=1
        result=dict(frame_id='base',position_m=p,target_position_m=params['position_m'],
                    orientation_xyzw=params['orientation_xyzw'],command_completed=True,
                    target_reached=not miss and actual is None)
        self.frame(name,result)
        self.e.after(op,self.motion,params,result)
        self.record(name,'robot.move_tip',result)

    def aperture(self,key,opening,measured):
        params=dict(opening=opening)
        op=NS(task_id=self.owner,id=key)
        self.e.before(op,self.gripper,params)
        self.step+=1
        self.frame(key,dict(position_m=self.w.robot['tcp_position_m'],
                            orientation_xyzw=self.w.robot['tcp_orientation_xyzw']))
        result=dict(command_completed=True,target_reached=measured==opening,
                    target_opening=opening,opening=measured)
        self.e.after(op,self.gripper,params,result)
        self.record(key,'robot.set_gripper',result)

    def verify(self,status,error=False):
        key=uuid4().hex
        if status!='PASS':
            self.e.invalidate_retention(self.owner,'grip',uncertain=status=='UNKNOWN',observed_at=100.+self.step)
        else:
            self.assertTrue(self.e.confirm_retention(self.owner,'frame'+str(self.step),100.+self.step,200.,'grip'))
        self.record(key,'evidence.verify',dict(status=status,service_error=error,
            reason='verification_deadline' if error else status,effect='payload_held',object_id='item',
            active_references={'grip_operation_id':'grip'},grip_context={},artifact_ids=[self.w.robot['artifact_id']],
            resource_handle=self.w.bindings['grip']['handle']))

    def state(self):
        with self.store.connection() as db:
            return self.e.state(db,self.e.device_instance('ladder'))

    def monitor(self):
        return self.w.retention(self.owner,'grip')

    def test_unknown_twice_then_pass_then_unknown_and_checked_release(self):
        self.move('inspection')
        self.verify('UNKNOWN')
        self.assertFalse(self.state()['verified'])
        self.assertEqual(self.monitor()['status'],'UNKNOWN')
        self.move('clearance')
        self.verify('UNKNOWN')
        self.move('transit')
        self.verify('PASS')
        self.assertEqual(self.monitor()['anchor_step'],self.step)
        self.verify('UNKNOWN')
        self.assertTrue(self.state()['verified'])
        self.move('release')
        self.verify('UNKNOWN')
        self.aperture('open',1.,1.)
        self.assertIsNone(self.monitor())
        self.assertNotIn('owner',self.state())

    def test_never_passed_timeout_still_reaches_checked_release(self):
        self.move('inspection')
        self.verify('UNKNOWN',error=True)
        self.move('clearance')
        self.move('transit')
        self.move('release')
        self.assertFalse(self.state()['verified'])
        self.aperture('open',1.,1.)

    def test_zero_inliers_and_suspected_loss_do_not_equal_failure(self):
        self.move('inspection')
        self.verify('PASS')
        self.monitor().update(status='UNKNOWN',monitor_status='SUSPECTED_LOSS',
                              reason='separated_cloud',metrics={'inlier_ratio':0.})
        self.move('clearance')
        self.verify('UNKNOWN')
        self.move('transit')

    def test_failure_sticky_explicit_safe_reset_only(self):
        self.move('inspection')
        self.verify('UNKNOWN')
        self.move('clearance')
        self.verify('FAIL')
        for _ in range(2):
            with self.assertRaises(AgenticError) as ctx:self.move('transit')
            self.assertEqual(ctx.exception.code,'precondition_failed')
        self.assertFalse(self.e.confirm_retention(self.owner,'late',110.,111.,'grip'))
        self.assertEqual(self.monitor()['monitor_status'],'LOST')
        self.aperture('explicit-reset',1.,1.)
        self.assertIsNone(self.monitor())

    def test_accepted_daemon_loss_stops_next_segment_not_other_grips(self):
        self.move('inspection')
        self.verify('UNKNOWN')
        def failure(grip):
            self.w.emit('verification.failed',owner=self.owner,step=self.step,operation='model',
                verification=dict(status='FAIL',failure_type='payload_lost',owner_acb_id=self.owner,
                    observed_step=self.step,episode_id=self.w.episode,grip_operation_id=grip))
        failure('old')
        self.move('clearance')
        failure('grip')
        with self.assertRaises(AgenticError):self.move('transit')
        with self.assertRaises(AgenticError):self.aperture('drop',1.,1.)

    def test_no_lift_no_transport(self):
        self.move('inspection',actual=.02)
        with self.assertRaises(AgenticError):self.move('clearance')
        self.assertIsNone(self.monitor())

    def test_newer_measured_observation_updates_unknown_and_keeps_grip(self):
        self.move('inspection')
        self.verify('UNKNOWN')
        initial=self.monitor()
        self.move('clearance')
        self.assertGreater(self.monitor()['last_processed_step'],initial['last_processed_step'])
        self.assertEqual(self.monitor()['status'],'UNKNOWN')
        self.assertEqual(self.monitor()['grip_operation_id'],'grip')
        self.move('transit')
        self.verify('FAIL')
        self.assertFalse(self.w.permits_segment(initial,dict(self.plan['release'])))
        with self.assertRaises(AgenticError):self.move('release')

    def test_stale_scene_does_not_authorize_a_valid_waypoint(self):
        self.move('inspection')
        self.verify('UNKNOWN')
        self.w.latest_perception_step-=1
        with self.assertRaises(AgenticError):self.move('clearance')
        self.w.latest_perception_step+=1
        self.move('clearance')

    def test_invalid_route_and_early_open_rejected(self):
        self.move('inspection')
        self.verify('UNKNOWN')
        for opening in (.5,1.):
            with self.assertRaises(AgenticError):self.aperture('drop',opening,opening)
        with self.assertRaises(AgenticError):self.move('transit')
        with self.assertRaises(AgenticError):self.e.before(NS(task_id='foreign'),self.motion,self.plan['clearance'])
        with self.store.transaction() as db:
            db.execute("""UPDATE native_operations SET body=json_set(body,
                '$.result.operation_plan.trajectory_check','arm_collision') WHERE id='plan'""")
        with self.assertRaises(AgenticError):self.move('clearance')

    def test_missed_lift_recheck_from_actual_pose_only(self):
        self.move('inspection',miss=.007)
        self.verify('UNKNOWN')
        with self.assertRaises(AgenticError) as ctx:self.move('clearance')
        self.assertEqual(ctx.exception.details['recheck'],'placement.plan')
        self.instance('item')
        self.instance('plate')
        inputs=self.w.remaining_inputs(self.owner,dict(before=self.w.robot['artifact_id'],
                                     instance_id='item',destination_id='plate'))
        self.assertEqual(inputs['start_operation_id'],'inspection')
        suffix=dict(self.plan,grip_operation_id='grip',start_operation_id='inspection',
                    observation_id=self.w.robot['artifact_id'],resume_from=waypoint(.107,.06))
        del suffix['inspection']
        self.record('unsafe','placement.plan',dict(status='UNKNOWN',object_id='item',operation_plan=suffix))
        with self.assertRaises(AgenticError):self.move('clearance')
        self.record('checked','placement.plan',dict(status='PASS',object_id='item',operation_plan=suffix))
        self.move('clearance')
        self.move('transit')

    def test_tcp_drift_and_changed_binding_rejected(self):
        self.move('inspection')
        self.verify('UNKNOWN')
        pose=self.w.robot['tcp_position_m']
        self.w.robot['tcp_position_m']=[.3,0.,.1]
        with self.assertRaises(AgenticError):self.move('clearance')
        self.w.robot['tcp_position_m']=pose
        self.w.bindings['grip']['candidate']='unrelated'
        with self.assertRaises(AgenticError):self.move('clearance')
