"""Public sensor metadata through the real SWS, with a controllable model transport."""
import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from uuid import uuid4
from unittest.mock import patch

from agentic.config import Config,initialize
from agentic.execution.acb.verification import (VerificationDaemon, VerificationTrigger,parse_result)
from agentic.kernel.runtime import Kernel
from agentic.kernel.services.world_state import WorldState
from agentic.sdk.errors import AgenticError


class FakeModels:
    def __init__(self):
        self.calls=[]
        self.requests={}
        self.sent=asyncio.Queue()

    def start(self,messages,session,**kwargs):
        key=uuid4().hex
        package=json.loads(messages[1]['content'][0]['text'])
        wait=asyncio.get_running_loop().create_future()
        item=dict(id=key,package=package,messages=messages,wait=wait,kwargs=kwargs)
        self.calls.append(item)
        async def execute():
            try:
                answer=await wait
                self.requests[key].update(state='succeeded',result=answer)
            finally:self.requests[key]['finished_at']=time.time()
        self.requests[key]=dict(started_at=time.time(),job=asyncio.create_task(execute()),state='running')
        self.sent.put_nowait(item)
        return dict(id=key)

    def cancel(self,key):
        self.requests[key]['job'].cancel()


class ShadowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root=Path(folder.name)/'runtime'
        self.k=Kernel(Config(initialize(root)))
        self.w=self.k.world=WorldState(self.k,root)
        self.w.reset('test')
        self.store=self.k.acbs.store
        self.key=self.store.create('session','test','test',[],{})['acb_id']
        self.lease=self.store.acquire(self.key,'test-owner',60)
        row=self.store.read(self.key)
        self.owner=self.k.acbs.agent.owner(row)
        self.clock=0.
        self.d=VerificationDaemon(self.k,row,self.lease,clock=lambda:self.clock)
        self.fake=self.d.models=FakeModels()
        await self.d.start()
        self.addAsyncCleanup(self.k.scheduler.shutdown)
        self.addAsyncCleanup(self.d.stop)
        self.plan=uuid4().hex
        self.grip=uuid4().hex
        self.motion='lift'
        self.w.session_id='stream'
        self.w.registry['test','stream',1]='target'
        self.sub=self.w.subscribe(self.owner,('verification.failed','verification.updated',
            'verification.budget_exhausted','verification.unavailable'))

    def notice(self,name,key,result=None,opening=None):
        command=name.startswith('robot.')
        op=SimpleNamespace(id=key,capability=name,owner=self.owner,task_id=self.key,
            kind='command' if command else 'query',state='running' if result is None else 'succeeded',
            started_at=time.time(),finished_at=None if result is None else time.time(),result=result)
        with self.store.transaction() as db:
            db.execute('INSERT OR REPLACE INTO native_operations VALUES(?,?,?)',
                       (key,self.key,json.dumps(vars(op))))
            if opening is not None:
                db.execute('INSERT INTO native_inputs VALUES(?,?)',(key,json.dumps(dict(opening=opening))))
        self.w.operation_notice(op)

    def frame(self,step,x=0,z=.020,opening=.44,angle=0,motion=None):
        op=motion or self.motion
        if op not in self.w._motion_owners:self.notice('robot.move_tip',op)
        f=dict(episode_id='test',step=step,artifact_id=f'{step:032x}',camera_id='main',
            operation_id=op,timestamp=time.time(),tcp_position_m=[x,0,z],
            tcp_orientation_xyzw=[0,0,math.sin(math.radians(angle)/2),math.cos(math.radians(angle)/2)],
            gripper_opening=opening)
        folder=self.w.root/'var/data/photos'/f['artifact_id']
        folder.mkdir(exist_ok=True,parents=True)
        (folder/'frame.jpg').write_bytes(b'test image placeholder')
        (folder/'metadata.json').write_text(json.dumps(dict(artifact_id=f['artifact_id'],step=step,
            image_available=True,frame_id='main',image_path=str(folder/'frame.jpg'))))
        self.w.frames[step]=f
        self.w.commit(step,[('robot',None,f)])
        self.w.latest_device_step=step
        return f

    def visible(self,step,seen,oid='target',conflict=False):
        state=dict(visible=seen,last_seen_step=step,track_id=1,session_id='stream',
            status='identity_uncertain' if conflict else 'observed' if seen else 'not_visible')
        self.w.commit(step,[('object',oid,state)])

    async def flush(self):
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    async def prepare(self,offset=0):
        f=self.frame(74+offset,z=.08,motion='approach'+str(offset))
        folder=self.w.root/'var/data/photos'/f['artifact_id']/'instance-instance'
        folder.mkdir(parents=True)
        for name in ('mask.png','points.npy'):(folder/name).touch()
        item=dict(object_id='target',observation_id=f['artifact_id'],step=f['step'],instance_id='instance',
            name='object',status='PASS',frame_id='base',mask_ref=f['artifact_id']+'/instance-instance/mask.png',
            point_cloud_ref=f['artifact_id']+'/instance-instance/points.npy')
        (folder/'instance.json').write_text(json.dumps(item))
        with self.store.transaction() as db:
            db.execute('INSERT INTO native_artifacts VALUES(?,?,?,?)',(f['artifact_id'],uuid4().hex,self.key,'{}'))
        changes=[]
        self.handle=self.w._publish(item,SimpleNamespace(id='locate',task_id=self.key),'locate',changes)
        changes.append(('binding',self.plan,dict(owner_acb=self.key,handle=self.handle,plan_operation=self.plan)))
        self.w.commit(f['step'],changes,self.plan)
        self.notice('grasp.plan',self.plan,dict(candidates=[
            dict(position_m=[.1,0,0],candidate_id='unused'),dict(position_m=[0,0,0],candidate_id='selected')]))
        await self.flush()
        self.assertIsNone(self.d.current)
        self.contact='contact'+str(offset)
        for step in range(75,81):self.frame(step+offset,z=0,motion=self.contact)
        self.notice('robot.move_tip',self.contact,dict(command_completed=True,target_reached=True,position_m=[0,0,0]))
        await self.flush()
        self.assertEqual(self.d.current.phase,'PREPARING')
        self.assertEqual(self.d.current.grasp_candidate_id,'selected')

    async def close(self,offset=0):
        await self.prepare(offset)
        self.notice('robot.set_gripper',self.grip,opening=0.)
        for step in range(81,89):self.frame(step+offset,z=0,motion=self.grip)
        binding=dict(owner_acb=self.key,handle=self.handle,grip_operation=self.grip,contact_operation=self.contact,
                     candidate='selected',plan_operation=self.plan)
        self.w.commit(88+offset,[('binding',self.grip,binding)],self.grip)
        self.notice('robot.set_gripper',self.grip,dict(command_completed=True,target_reached=False,
                     stable=True,target_opening=0.,opening=.44))
        await self.flush()
        self.assertEqual(self.d.current.phase,'MONITORING')

    async def first(self):
        await self.close()
        self.frame(89,z=.01)
        await self.flush()
        self.assertFalse(self.fake.calls)
        self.frame(90)
        return await self.request()

    async def request(self):
        return await asyncio.wait_for(self.fake.sent.get(),2)

    async def answer(self,status,fail='payload_lost',bad=False):
        req=self.fake.calls[-1]
        step=req['package']['frames'][-1]['step']
        reply=dict(status=status,event=fail if status=='FAIL' else None,
                   reason='test only',evidence_steps=[step+1 if bad else step])
        req['wait'].set_result(dict(content=json.dumps(reply),finish_reason='stop'))
        await asyncio.wait_for(asyncio.shield(self.d.job),2)
        await self.flush()

    async def test_full_sequence(self):
        first=await self.first()
        self.assertEqual([f['step'] for f in first['package']['frames']],[74,88,89,90])
        self.assertEqual(len(first['messages'][1]['content']),5)
        self.assertNotIn('dense_raw_status',str(first['package']))
        self.assertFalse(first['package']['depth_occupancy']['valid'])
        self.assertIsNone(first['package']['relative_motion']['match_ratio'])
        self.frame(94,x=.01)
        self.frame(96,x=.012)
        self.visible(96,False)
        await self.flush()
        self.assertEqual(self.d.current.latest_device_step,96)
        self.clock=1
        await self.answer('UNKNOWN')
        self.frame(98,x=.02)
        await self.flush()
        self.assertEqual(len(self.fake.calls),1)
        self.frame(100,x=.032)
        second=await self.request()
        self.frame(106,x=.033)
        self.visible(106,True)
        await self.flush()
        self.assertEqual([f['step'] for f in second['package']['frames']],[74,88,90,100])
        self.assertEqual(second['package']['previous_verification']['status'],'UNKNOWN')
        self.clock=2
        await self.answer('UNKNOWN')
        third=await self.request()
        self.assertEqual(third['package']['trigger'],['visibility_recovered'])
        self.assertEqual([f['step'] for f in third['package']['frames']],[74,88,100,106])
        self.frame(112,x=.034)
        await self.answer('PASS')
        self.assertEqual(self.d.current.previous_model_result['evidence_steps'],[106])
        self.assertEqual(self.d.current.status,'PASS')
        self.assertTrue(self.d.current.budget_reported)
        self.notice('robot.set_gripper','release',opening=1)
        self.frame(120,opening=1,motion='release')
        self.notice('robot.set_gripper','release',dict(command_completed=True,target_opening=1.,target_reached=True))
        await self.flush()
        self.assertIsNone(self.d.current)
        self.assertEqual(len(self.fake.calls),3)
        import os, shutil
        output=os.environ.get('ULTRON_SHADOW_TEST_REPORT')
        if output:
            Path(output).mkdir(exist_ok=True,parents=True)
            for name in ('verification-events.jsonl','verification-requests.jsonl'):
                shutil.copy2(self.d.directory/name,Path(output)/name)

    async def test_pending_pass_and_anomaly(self):
        await self.first()
        self.visible(90,False)
        self.frame(92,x=.031)
        self.visible(92,True)
        self.clock=1.
        await self.answer('PASS')
        self.frame(93,x=.15,angle=30,opening=.37)
        await self.flush()
        self.assertEqual(len(self.fake.calls),1)
        self.frame(94,x=.15,angle=30,opening=.36)
        self.assertEqual((await self.request())['package']['trigger'],['gripper_opening_changed'])

    async def test_translation_rotation_and_merging(self):
        await self.first()
        self.clock=1.
        self.frame(91,x=.029,angle=14,opening=.37)
        await self.flush()
        self.assertFalse(self.d.current.pending_trigger_reasons)
        self.frame(92,x=.030)
        self.frame(93,angle=15)
        self.frame(94,opening=.36)
        await self.flush()
        self.assertEqual(len(self.fake.calls),1)
        await self.answer('UNKNOWN')
        self.assertEqual(set((await self.request())['package']['trigger']),{'gripper_opening_changed','tcp_pose_changed'})
        self.clock=2.
        await self.answer('UNKNOWN')
        self.frame(95,angle=14,opening=.36)
        await self.flush()
        self.assertEqual(len(self.fake.calls),2)
        self.frame(96,angle=15,opening=.36)
        await self.request()
        await self.answer('UNKNOWN')
        self.frame(99,x=.31)
        await self.flush()
        self.assertEqual(len(self.fake.calls),3)
        self.assertEqual(self.d.current.status,'UNKNOWN')

    async def test_no_repeat_then_failure_once(self):
        await self.first()
        self.clock=1.
        await self.answer('UNKNOWN')
        self.w.commit(90,[('robot',None,self.w.frames[90])])
        self.visible(90,True,'other')
        self.frame(91,x=.029)
        await self.flush()
        self.assertEqual(len(self.fake.calls),1)
        self.frame(92,x=.030)
        await self.request()
        await self.answer('FAIL')
        self.frame(93,x=.09)
        await self.flush()
        self.assertEqual(self.d.current.failure_event['failure_type'],'payload_lost')
        self.assertEqual(len(self.fake.calls),2)
        accepted=[e for e in self.store.events(self.key)['events'] if e['event']=='verification.failed']
        self.assertEqual(len(accepted),1)
        self.assertEqual(accepted[0]['payload']['grip_operation_id'],self.grip)

    async def test_timer_once(self):
        self.d.clock=time.monotonic
        self.d.config=VerificationTrigger(min_request_interval_s=.15)
        await self.first()
        self.frame(91,x=.031)
        await self.answer('UNKNOWN')
        self.assertIsNotNone(self.d.timer)
        await self.request()
        self.assertIsNone(self.d.timer)
        await self.answer('UNKNOWN')
        self.assertEqual(len(self.fake.calls),2)

    async def test_release_during_inference(self):
        req=await self.first()
        self.notice('robot.set_gripper','open',opening=1)
        self.frame(96,motion='open',opening=1)
        await self.flush()
        await asyncio.gather(self.d.job,return_exceptions=True)
        self.assertTrue(req['wait'].cancelled())
        self.assertEqual(self.d.current.status,'UNKNOWN')
        self.assertEqual(len(self.fake.calls),1)

    async def test_timeout_and_invalid_output(self):
        self.d.config=VerificationTrigger(request_timeout_s=.05)
        await self.first()
        await asyncio.wait_for(self.d.job,2)
        self.assertEqual(self.d.current.status,'UNKNOWN')
        self.assertEqual((await self.sub.__anext__()).event_type,'verification.unavailable')
        self.clock=1
        self.frame(99,x=.035)
        await self.request()
        await self.answer('FAIL',bad=True)
        self.assertIsNone(self.d.current.failure_event)
        self.assertEqual((await self.sub.__anext__()).event_type,'verification.unavailable')

    async def test_short_inexact_lift_and_zero(self):
        await self.close()
        self.frame(90,z=0.)
        self.notice('robot.move_tip','lift',dict(target_reached=False,command_completed=True))
        await self.flush()
        self.assertFalse(self.fake.calls)
        self.frame(91,z=.01)
        self.notice('robot.move_tip','lift',dict(target_reached=False,command_completed=True))
        await self.request()

    async def test_new_closure_invalidates_before_completion(self):
        await self.first()
        old=self.d.current
        self.notice('robot.set_gripper','new-grip',opening=0.)
        self.assertFalse(self.d._valid(old))
        await self.flush()
        self.assertTrue(old.closed)
        self.assertIsNone(self.d.current)
        self.assertTrue(self.sub.queue.empty())

    async def test_missing_rgb_preserves_measured_change_without_stale_image(self):
        await self.first()
        self.clock=2
        frame=self.frame(91,opening=.32)
        (self.w.root/'var/data/photos'/frame['artifact_id']/'frame.jpg').unlink()
        await self.flush()
        await self.answer('PASS')
        self.assertTrue(self.d.current.last_completed_request['discarded'])
        self.assertEqual(len(self.fake.calls),1)
        self.frame(92,opening=.41)
        req=await self.request()
        self.assertEqual(req['package']['frames'][-1]['step'],92)
        self.assertIn('gripper_opening_changed',req['package']['trigger'])
        self.assertIn([91,.32],req['package']['gripper']['opening_history'])

    async def test_same_lease_cannot_supply_other_attempt_frames(self):
        self.frame(40,motion='prior')
        req=await self.first()
        owner=req['kwargs']['owner']
        current=req['package']['frames'][-1]['artifact_id']
        for step in (40,75,81):
            self.assertFalse(self.w.verification_images(owner,{current,self.w.frames[step]['artifact_id']}))
        self.assertTrue(self.w.verification_images(owner,{current,self.w.frames[74]['artifact_id']}))

    async def test_new_generation_and_lease(self):
        await self.first()
        old=self.d.current
        self.notice('robot.set_gripper','replacement',opening=0)
        self.notice('robot.set_gripper','replacement',dict(command_completed=True,target_opening=0))
        await self.flush()
        self.assertTrue(old.closed)
        self.plan,self.grip,self.motion=uuid4().hex,uuid4().hex,'lift2'
        await self.close(30)
        self.assertEqual(self.d.current.grasp_generation,2)
        self.assertIsNone(self.d.current.previous_model_result)
        with self.store.edit(self.key) as (_,row):row['agent_epoch']+=1
        self.frame(120)
        await self.flush()
        self.assertFalse(self.d.active)
        self.assertNotIn(self.d.subscription.id,self.w.subscriptions)

    async def test_manager_cancel_no_leaked_subscriptions(self):
        await self.d.stop()
        with self.store.edit(self.key) as (_,row):row['lease_until']=0
        ready=asyncio.Event()
        async def turn(*args):
            ready.set()
            await asyncio.Event().wait()
        with patch.object(self.k.acbs.agent,'turn',turn):
            job=asyncio.create_task(self.k.acbs.run(self.key))
            await asyncio.wait_for(ready.wait(),2)
            monitor=self.k.acbs.verifiers[self.key]
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)
        self.assertFalse(monitor.active)
        self.assertNotIn(monitor.subscription.id,self.w.subscriptions)
        self.assertTrue(monitor.worker.done() and monitor.reader.done())
        self.assertFalse(self.fake.calls)

    async def test_isolation_and_commit(self):
        with self.assertRaises(AgenticError):
            self.w.subscribe(dict(self.owner,session_id='other'),('device.state.updated',))
        s=self.w.subscribe(self.owner,('device.state.updated',))
        self.w.emit('device.state.updated',owner='foreign')
        self.assertTrue(s.queue.empty())
        self.frame(42)
        e=await s.__anext__()
        self.assertEqual((e.observed_step,e.world_version),(42,self.w.version))
        self.assertEqual(self.w.robot['step'],42)
        with self.store.connection() as db:
            self.assertTrue(db.execute('select 1 from world_history where state_version=?',(e.world_version,)).fetchone())
        self.w.unsubscribe(s.id)


    async def test_pass_then_suspected_loss(self):
        await self.first()
        await self.answer('PASS')
        self.clock=1
        self.frame(91,x=.045)
        self.w.emit('retention.updated',owner=self.key,grip='unrelated',step=91,status='LOST')
        await self.flush()
        self.assertEqual(len(self.fake.calls),1)
        self.w.emit('retention.updated',owner=self.key,grip=self.grip,step=91,status='SUSPECTED_LOSS')
        req=await self.request()
        self.assertEqual(req['package']['trigger'],['suspected_loss'])
        self.assertEqual(req['package']['previous_verification']['status'],'PASS')
        await self.answer('FAIL')
        self.assertEqual(self.d.current.phase,'FAILED')

    async def test_shared_context_contains_only_accepted_shadow_assessments(self):
        from agentic.execution.acb.context import shared_messages
        await self.first()
        self.frame(93,opening=.30)
        self.clock=1
        await self.flush()
        await self.answer('PASS')
        await self.request()
        self.assertTrue(self.d.current.last_completed_request['discarded'])
        await self.answer('FAIL')
        with self.store.connection() as db:
            row=self.store.read(self.key,db)
            msgs=shared_messages(db,row,[dict(role='user',content='Continue')],self.w.episode,{},8192)
        view=json.loads(msgs[0]['content'])['acb_context']
        entries=[e for e in view['history'] if e['role']=='shadow_assessment']
        self.assertEqual([e['status'] for e in entries],['FAIL'])
        self.assertEqual(entries[0]['grip_operation_id'],self.grip)
        self.assertEqual(entries[0]['observed_step'],93)
        self.assertEqual(row['verified_progress'],{})

    async def test_newer_anomaly_discards_old_pass(self):
        await self.first()
        self.frame(93,opening=.30)
        self.clock=1
        await self.flush()
        await self.answer('PASS')
        req=await self.request()
        self.assertEqual(req['package']['trigger'],['gripper_opening_changed'])
        self.assertEqual(self.d.current.status,'UNKNOWN')
        self.assertTrue(self.sub.queue.empty())
        self.assertTrue(self.d.current.last_completed_request['discarded'])

    async def test_pass_suppresses_third_request(self):
        await self.first()
        await self.answer('UNKNOWN')
        self.clock=1
        self.frame(100,x=.032)
        await self.request()
        self.visible(100,False)
        self.frame(106,x=.042)
        self.visible(106,True)
        self.clock=2
        await self.flush()
        self.assertIn('visibility_recovered',self.d.current.pending_trigger_reasons)
        await self.answer('PASS')
        self.assertFalse(self.d.current.pending_trigger_reasons)
        self.assertEqual(len(self.fake.calls),2)
        self.assertEqual(self.d.current.previous_model_result['evidence_steps'],[100])

    async def test_episode_reset_and_unknown_identity(self):
        await self.first()
        await self.answer('UNKNOWN')
        self.clock=1.
        self.visible(90,False)
        self.frame(92)
        self.visible(92,True,conflict=True)
        req=await self.request()
        self.assertEqual(req['package']['trigger'],['identity_conflict'])
        self.assertIsNone(req['package']['visibility']['current'])
        old=self.d.current
        self.w.reset('other')
        await self.flush()
        self.assertTrue(old.closed)
        self.assertIsNone(self.d.current)
        self.assertFalse(old.failure_event)

    async def test_no_image_no_call_and_distinct_artifact_ownership(self):
        await self.close()
        f=self.frame(90)
        path=self.w.root/'var/data/photos'/f['artifact_id']/'frame.jpg'
        path.unlink()
        await self.flush()
        self.assertEqual([],self.fake.calls)
        self.frame(91)
        req=await self.request()
        ids={f['artifact_id'] for f in req['package']['frames']}
        owner=req['kwargs']['owner']
        self.assertTrue(self.w.verification_images(owner,ids))
        self.assertFalse(self.w.verification_images(dict(owner,attempt_id='stale'),ids))
        self.assertFalse(self.w.verification_images(dict(owner,episode_id='other'),ids))
        self.assertFalse(self.w.verification_images(dict(owner,grip_operation_id='other'),ids))
        self.assertFalse(self.w.verification_images(owner,ids|{'nonexistent'}))
        with self.assertRaises(AgenticError):
            self.k.models.start(req['messages'],'session',owner=self.owner)

    async def test_stale_model_after_replacement_is_not_published(self):
        await self.first()
        job=self.d.job
        self.w._grip_fence[self.key]='new-grip'
        self.fake.calls[-1]['wait'].set_result(dict(content=json.dumps(
            dict(status='FAIL',event='grasp_failed',reason='stale',evidence_steps=[90]))))
        await job
        self.assertTrue(self.d.current.last_completed_request['discarded'])
        self.assertIsNone(self.d.current.failure_event)
        self.assertTrue(self.sub.queue.empty())

    async def test_no_publish_on_rollback(self):
        self.frame(35)
        sub=self.w.subscribe(self.owner,('device.state.updated',))
        version=self.w.version
        with self.assertRaises(ValueError):
            self.w.commit(35,[('robot',None,dict(self.w.frames[35],bad=float('nan')))])
        self.assertEqual(self.w.version,version)
        self.assertTrue(sub.queue.empty())

    async def test_no_physical_commands_and_teardown(self):
        await self.first()
        await self.d.stop()
        self.assertTrue(self.d.job is None or self.d.job.done())
        self.assertFalse(self.d.active)
        self.assertTrue(all(item['job'].done() for item in self.fake.requests.values()))
        self.assertNotIn(self.d.subscription.id,self.w.subscriptions)
        self.assertFalse(self.k.scheduler.operations)
        self.assertFalse(self.w.relations)

    def test_reject_bad_protocol(self):
        for reply in [dict(content='{}',finish_reason='length'),dict(content='bad'),
                      dict(content='{"status":"FAIL","event":"other","reason":"x","evidence_steps":[90]}'),
                      dict(content='{"status":"PASS","event":null,"reason":"x","evidence_steps":[99]}')]:
            with self.assertRaises(ValueError):parse_result(reply,{90})

    def stream_cloud(self,f,points,*,support=0.,track=1,missing=False):
        import numpy as np
        from PIL import Image
        step=f['step']
        frame=f['artifact_id']
        path=self.w.root/'var/data/photos'/frame
        folder=path/'instance-test'
        folder.mkdir()
        mask=np.ones((len(points),1),dtype=np.uint8)
        Image.fromarray(mask).save(folder/'mask.png')
        np.save(folder/'points.npy',points)
        camera=np.diag([1.,-1.,-1.,1.])
        camera[2,3]=.5
        np.savez(path/'rgbd.npz',intrinsics=np.diag([500,500,1]),
                 base_from_camera=camera,
                 depth_m=np.full((len(points),1),.5))
        info=dict(status='PASS',frame_id='base',observation_id=frame,step=step,instance_id='test',
            name='object',object_id='target',mask_ref=frame+'/instance-test/mask.png',
            point_cloud_ref=frame+'/instance-test/points.npy',support_z_m=support,
            extent_m=np.ptp(points,axis=0).tolist(),quality=dict(points=len(points)))
        (folder/'instance.json').write_text(json.dumps(info))
        changes=[]
        handle=self.w._publish(info,SimpleNamespace(id='stream'+str(step)),'stream',changes,'stream')
        state=dict(visible=True,last_seen_step=step,track_id=track,session_id='stream',
                   status='observed',resource_handle=handle,object_id='target')
        if missing:(folder/'points.npy').unlink()
        self.w.commit(step,changes+[('object','target',state)])
        return handle

    async def physical_close(self,active=True):
        import numpy as np
        from agentic.adapters.robot_ladder import LadderRobot
        from agentic.kernel.catalog import Catalog
        self.k.catalog=Catalog()
        LadderRobot(self.k.config).register(self.k.catalog)
        self.k.effects.world=self.w
        f=self.frame(74,z=.08,motion='approach')
        self.points=np.array([[x,y,z] for x in np.linspace(-.04,.04,21)
                              for y in (-.006,.006) for z in (0.,.015,.025)])
        handle=self.stream_cloud(f,self.points)
        with self.store.transaction() as db:
            db.execute('INSERT INTO native_artifacts VALUES(?,?,?,?)',(f['artifact_id'],uuid4().hex,self.key,'{}'))
        folder=self.w.root/'var/data/photos'/f['artifact_id']/'grasp-test'
        folder.mkdir()
        (folder/'plan.json').write_text(json.dumps(dict(
            descriptor=dict(offset_open=[0,0,0],extents_open=[.05,.03,.04]))))
        self.w.commit(74,[('binding',self.plan,dict(owner_acb=self.key,handle=handle,plan_operation=self.plan))])
        self.notice('grasp.plan',self.plan,dict(observation_id=f['artifact_id'],instance_id='test',
            point_cloud_ref=self.w.resources[handle].cloud,audit_ref=f['artifact_id']+'/grasp-test/plan.json',
            candidates=[dict(candidate_id='selected',position_m=[0,0,.02],orientation_xyzw=[0,0,0,1],
                             model_pose=[[1,0,0,0],[0,1,0,0],[0,0,1,.02],[0,0,0,1]])]))
        self.frame(75,motion='contact')
        self.notice('robot.move_tip','contact',dict(command_completed=True,target_reached=True,position_m=[0,0,.02]))
        self.notice('robot.set_gripper',self.grip,opening=0.)
        self.frame(76,motion=self.grip)
        binding=dict(owner_acb=self.key,handle=handle,grip_operation=self.grip,contact_operation='contact',
                     candidate='selected',plan_operation=self.plan)
        changes=[('binding',self.grip,binding)]
        if active:
            self.k.effects.before(SimpleNamespace(task_id=self.key,id=self.grip),
                self.k.catalog.get('robot.set_gripper'),dict(opening=0.))
            rel=dict(subject='target',predicate='held_by',object='gripper',status='UNKNOWN',
                     **self.w._grip_scope(binding,76))
            changes.append(('relation',('target','held_by','gripper'),rel))
        self.w.commit(76,changes)
        self.notice('robot.set_gripper',self.grip,dict(command_completed=True,target_opening=0.,
                    stable=True,opening=.44,target_reached=False))
        await self.flush()
        self.assertEqual(self.d.current.phase,'MONITORING')

    async def observed(self,step,points=None,*,x=0.,z=.08,angle=0.,opening=.44,**kwargs):
        f=self.frame(step,x=x,z=z,angle=angle,opening=opening)
        self.stream_cloud(f,self.points if points is None else points,**kwargs)
        await self.flush()
        await self.d.measurements.join()

    async def test_exception_mode_no_routine_model_or_depth(self):
        self.d.config=VerificationTrigger(mode='exceptions')
        await self.physical_close()
        await self.observed(77,missing=True)
        await self.observed(78,x=.04,missing=True)
        await self.d.measured()
        self.assertEqual(self.d.current.model_call_count,0)
        self.assertFalse(self.d.current.window.depth)
        self.assertIsNone(self.d.current.failure_event)
        self.w.emit('retention.updated',owner=self.key,step=78,grip=self.grip,status='SUSPECTED_LOSS')
        await self.request()
        self.assertEqual(self.d.current.model_call_count,1)
        await self.answer('UNKNOWN')

    async def test_exception_mode_empty_is_accepted_without_model(self):
        self.d.config=VerificationTrigger(mode='exceptions')
        await self.physical_close()
        for step in (77,78,79):
            await self.observed(step)
        await self.d.measured()
        c=self.d.current
        self.assertEqual(c.model_call_count,0)
        self.assertTrue(c.failure_event['kernel_accepted'])
        self.assertEqual(c.failure_event['evidence_steps'],[77,78,79])
        self.assertEqual(self.w.retention(self.key,self.grip)['monitor_status'],'LOST')

    async def test_empty_while_model_busy_late_pass_cannot_override(self):
        await self.physical_close()
        await self.observed(77)
        await self.request()
        await self.observed(78)
        c=self.d.current
        self.assertIsNone(c.failure_event)
        await self.observed(79)
        self.assertTrue(c.failure_event['kernel_accepted'])
        self.assertEqual(c.failure_event['evidence_steps'],[77,78,79])
        self.assertEqual(c.failure_event['source'],'physical_rule')
        self.assertIsNone(c.failure_event['model_operation_id'])
        self.assertEqual(self.w.retention(self.key,self.grip)['monitor_status'],'LOST')
        with self.assertRaises(AgenticError) as exc:
            self.k.effects.before(SimpleNamespace(task_id=self.key,id='next'),
                self.k.catalog.get('robot.move_tip'),dict(position_m=[.1,0,.08]))
        self.assertEqual(exc.exception.code,'precondition_failed')
        await self.answer('PASS')
        self.w.emit('gripper.closed',owner=self.key,operation=self.grip,step=76,
                    binding=self.w.bindings[self.grip],receipt=c.closure)
        await self.observed(80)
        self.assertIs(self.d.current,c)
        self.assertEqual(c.status,'FAIL')
        self.assertTrue(c.last_completed_request['discarded'])
        self.assertEqual(self.sub.queue.qsize(),1)

    async def test_physical_failure_overrides_previous_pass(self):
        await self.physical_close()
        await self.observed(77)
        await self.request()
        await self.answer('PASS')
        for step in (78,79):await self.observed(step)
        self.assertEqual(self.d.current.failure_event['event'],'grasp_failed')
        self.assertEqual(len(self.fake.calls),1)

    async def test_real_frame_ingestion_preserves_empty_reset_fence(self):
        await self.physical_close()
        for step in (77,78,79):
            await self.observed(step,opening=0.)
        self.assertTrue(self.d.current.failure_event['kernel_accepted'])
        frames=self.w.data/'test'/'frames'
        frames.mkdir(parents=True,exist_ok=True)
        sample=dict(self.w.frames[79],step=80,artifact_id=f'{80:032x}')
        (frames/'000080.json').write_text(json.dumps(sample))
        (self.w.data/'current.json').write_text(json.dumps(dict(episode_id='test',step=80)))
        self.w.refresh()
        self.assertIs(self.w.robot,self.w.frames[80])
        self.assertFalse(self.w.empty_for_reset(self.key,self.grip))
        self.w.latest_perception_step=80
        self.assertTrue(self.w.empty_for_reset(self.key,self.grip))
        self.w.robot=self.w.frames[79]
        self.assertFalse(self.w.empty_for_reset(self.key,self.grip))

    async def test_shifted_to_table_with_four_empty_readings_reports_loss(self):
        await self.physical_close()
        dropped=self.points+[.09,0.,0.]
        for step in (77,78,79):
            await self.observed(step,dropped,opening=0.)
            self.assertIsNone(self.d.current.failure_event)
        await self.observed(80,dropped,opening=0.)
        failure=self.d.current.failure_event
        self.assertTrue(failure['kernel_accepted'])
        self.assertEqual(failure['failure_type'],'payload_lost')
        self.assertEqual(failure['evidence_steps'],[77,78,79,80])
        self.assertFalse(self.w.empty_for_reset(self.key,self.grip))
        self.w.latest_perception_step=80
        self.assertTrue(self.w.empty_for_reset(self.key,self.grip))

    async def test_miss_from_closure_requires_a_stationary_separated_target(self):
        await self.physical_close()
        self.d.current.closure=dict(self.d.current.closure,opening=0.)
        shifted=self.points+[.09,0.,0.]
        for step in (77,78,79):
            await self.observed(step,shifted,opening=0.)
            self.assertIsNone(self.d.current.failure_event)
        await self.observed(80,shifted,opening=0.)
        failure=self.d.current.failure_event
        self.assertEqual(failure['failure_type'],'grasp_failed')
        self.assertTrue(failure['kernel_accepted'])

    async def test_opening_or_separation_alone_is_not_loss(self):
        await self.physical_close()
        for step in range(77,81):
            await self.observed(step,self.points+[.09,0.,0.],opening=.44)
        for step in range(81,85):
            await self.observed(step,self.points+[.09,0.,.055],opening=0.)
        for step in range(85,89):
            await self.observed(step,self.points+[.09*(step-83),0.,0.],opening=0.)
        self.assertIsNone(self.d.current.failure_event)

    async def test_shadow_event_without_active_kernel_grip(self):
        await self.physical_close(active=False)
        await self.observed(77)
        await self.request()
        await self.answer('UNKNOWN')
        for step in (78,79):await self.observed(step)
        self.assertFalse(self.d.current.failure_event['kernel_accepted'])
        self.assertFalse(self.w.relations)

    async def test_empty_window_breaks_on_occlusion_conflict_gap_or_missing_cloud(self):
        await self.physical_close()
        step=77
        for mode in ('conflict','hidden','gap','missing','track'):
            await self.observed(step)
            await self.observed(step+1)
            if mode=='missing':await self.observed(step+2,missing=True)
            elif mode=='track':await self.observed(step+2,track=2)
            elif mode!='gap':
                self.frame(step+2,z=.08)
                self.visible(step+2,False,conflict=mode=='conflict')
            step+=3
        await self.observed(step)
        self.assertIsNone(self.d.current.failure_event)
        self.assertEqual(len(self.d.current.window.empty_window),1)

    async def test_zero_opening_insufficient_lift_or_partial_jaw_overlap(self):
        await self.physical_close()
        for i in range(3):
            await self.observed(77+i,z=.039,opening=0.)
        self.assertFalse(self.d.current.window.empty_window)
        for i in range(3):
            # One point remains in the possible swept volume. No trimming.
            points=self.points.copy()
            points[-1]=[0.,0.,.05]
            await self.observed(80+i,points,z=.06,opening=0.)
        self.assertIsNone(self.d.current.failure_event)
        self.assertFalse(self.d.current.window.empty_window)

    async def test_positive_gap_inside_uncertainty_is_not_complete_separation(self):
        await self.physical_close()
        for step in (77,78,79):
            await self.observed(step,z=.05,opening=0.)
        values=[json.loads(line) for line in (self.d.directory/'verification-events.jsonl').read_text().splitlines()]
        gaps=[v for v in values if v.get('measurement')=='empty']
        self.assertEqual(len(gaps),3)
        for v in gaps:
            self.assertTrue(v['at_source'] and v['on_support'])
            self.assertLess(0,v['separation_m'])
            self.assertLess(v['separation_m'],v['tolerance_m'])
        self.assertIsNone(self.d.current.failure_event)

    async def test_release_fence_invalidates_queued_third_sample(self):
        import threading
        from agentic.execution.acb import verification
        await self.physical_close()
        await self.observed(77)
        await self.observed(78)
        ready,proceed=threading.Event(),threading.Event()
        measure=verification.empty_measurement
        def delayed(*args):
            result=measure(*args)
            ready.set()
            proceed.wait(2)
            return result
        with patch.object(verification,'empty_measurement',delayed):
            self.stream_cloud(self.frame(79,z=.08),self.points)
            try:
                self.assertTrue(await asyncio.to_thread(ready.wait,2))
                self.notice('robot.set_gripper','release',opening=1.)
            finally:
                proceed.set()
            await self.d.measurements.join()
        self.assertIsNone(self.d.current.failure_event)
        self.assertNotEqual(self.d.current.status,'FAIL')

    async def test_partial_target_changed_support_and_displaced_object(self):
        await self.physical_close()
        for i in range(3):await self.observed(77+i,self.points[:42])
        for i in range(3):await self.observed(80+i,support=-.02)
        for i in range(3):await self.observed(83+i,self.points+[.15,0,0])
        self.assertFalse(self.d.current.window.empty_window)
        self.assertIsNone(self.d.current.failure_event)

    async def test_held_target_rotates_slides_and_translates(self):
        from scipy.spatial.transform import Rotation
        await self.physical_close()
        for i in range(5):
            q=Rotation.from_euler('z',30*i,degrees=True)
            points=q.apply(self.points+[.002*i,0,-.02])+[.04*i,0,.08]
            await self.observed(77+i,points,x=.04*i,angle=30*i,opening=.44-.02*i)
        self.assertFalse(self.d.current.window.empty_window)
        self.assertIsNone(self.d.current.failure_event)
        self.assertTrue(self.d.current.window.relative[81].result()['available'])
