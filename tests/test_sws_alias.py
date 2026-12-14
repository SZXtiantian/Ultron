"""Exercise alias claims through the native ACB, scheduler and SWS stream."""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import UUID, uuid4, uuid5

from agentic.config import Config, initialize
from agentic.execution.acb.planning import execution_outcome
from agentic.kernel.permissions import Permissions
from agentic.kernel.runtime import Kernel
from agentic.kernel.services.physical_evidence import support_reference
from agentic.kernel.services.world_state import WorldState


class Scene:
    def __init__(self, root, episode):
        config=Config(initialize(root))
        config.robot.update(backend='ladder')
        config.vision.update(geometry_python=sys.executable,instance_segmenter='sam3')
        self.k=Kernel(config)
        self.w=self.k.world=self.k.effects.world=WorldState(self.k,root)
        self.w.reset(episode)
        self.store=self.k.acbs.store
        self.key=self.store.create('session','request','move the items',[],{})['acb_id']
        self.store.acquire(self.key,'runner',100)
        self.k.scheduler.permissions=Permissions(True,False)
        self.request=AsyncMock(side_effect=AssertionError('unexpected segmentation'))
        self.k.discovery.sam3=NS(request=self.request)
        self.photos=root/'var/data/photos'

    def publish(self, frame, stream, tracks, producer, photo):
        w=self.w
        step=frame['step']
        with self.store.transaction() as db:
            db.execute('INSERT INTO native_artifacts VALUES(?,?,?,?)',
                       (frame['artifact_id'],photo['id'],self.key,'{}'))
            db.execute('INSERT INTO native_operations VALUES(?,?,?)',
                       (photo['id'],self.key,json.dumps(dict(photo,task_id=self.key))))
        w.frames[step]=frame
        w.commit(step,[('robot',None,frame)])
        w.latest_device_step=step
        w.accept(NS(id=producer,state='succeeded',queue_wait_s=0.,finished_at=stream.get('finished_at',step),
                    result=dict(stream,tracks=tracks)))
        assert not w.error, w.error

    async def locate(self, params):
        owner=self.k.acbs.agent.owner(self.store.read(self.key),'agent',None,uuid4().hex)
        sched=self.k.scheduler
        key=sched.submit(self.key,'perception.locate',params,owner=owner)
        await asyncio.wait_for(sched.events[key].wait(),10)
        op=sched.operations[key]
        assert op.state=='succeeded', op.error
        return op.result


class AliasTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Scene(Path(tmp.name)/'runtime','scene')
        self.addAsyncCleanup(self.s.k.scheduler.shutdown)
        self.session=uuid4().hex
        self.w=self.s.w
        self.publish([5,24])

    def publish(self, offsets):
        import numpy as np
        from PIL import Image
        step=self.w.latest_device_step+1
        self.fid=uuid4().hex
        scene=self.s.photos/self.fid
        scene.mkdir(parents=True)
        frame=dict(episode_id='scene',artifact_id=self.fid,step=step,timestamp=step,operation_id=None)
        photo=dict(id=uuid4().hex,capability='robot.snapshot',state='succeeded',started_at=step,
                   result=dict(image_available=True,artifact_id=self.fid))
        tracks=[]
        for i,l in enumerate(offsets):
            key=uuid4().hex
            folder=scene/('instance-'+key)
            folder.mkdir()
            mask=np.zeros((40,70),dtype=np.uint8)
            mask[10:20,l:l+14]=255
            Image.fromarray(mask).save(folder/'mask.png')
            center=[l*.003,0.,.02]
            np.save(folder/'points.npy',np.tile(center,(140,1)))
            info=dict(object_id=uuid5(UUID(self.session),str(i)).hex,instance_id=key,observation_id=self.fid,
                      name='part',step=step,frame_id='base',status='PASS',center_m=center,extent_m=[.04,.03,.02],
                      region=dict(name='part',pixel=[l+5,15],bounds=[l,10,l+13,19]),yaw_rad=0.,
                      mask_ref=f'{self.fid}/instance-{key}/mask.png',point_cloud_ref=f'{self.fid}/instance-{key}/points.npy')
            (folder/'instance.json').write_text(json.dumps(info))
            tracks.append(dict(track_id=i,category='part',instance=info,position_m=center,bbox=info['region']['bounds'],
                               mask_ref=info['mask_ref'],score=.95))
        self.s.publish(frame,dict(step=step,status='PASS',session_id=self.session,episode_id='scene'),
                       tracks,'stream'+str(step),photo)

    def locate(self, name='part_a', x=12, bounds=(3,5,29,24)):
        return self.s.locate(dict(before=self.fid,target=dict(name=name,pixel=[x,15],bounds=list(bounds))))

    async def test_initial_registration_uses_concepts(self):
        k=self.s.k
        owner=k.acbs.agent.owner(self.s.store.read(self.s.key),'agent',None,uuid4().hex)
        call=k.scheduler.submit(self.s.key,'world.register',
            dict(artifact_id=self.fid,categories=['part_a','part_b','bowl']),owner=owner)
        await asyncio.wait_for(k.scheduler.events[call].wait(),10)
        self.assertEqual(k.scheduler.operations[call].result['categories'],['part','bowl'])

    async def test_overlapping_boxes_and_alias_reference(self):
        a,b=await asyncio.gather(self.locate(),self.locate('part_b',29,(13,6,39,25)))
        self.assertEqual((a['track_id'],b['track_id']),(0,1))
        self.assertNotEqual(a['object_id'],b['object_id'])
        self.assertEqual(len(self.w.objects),2)
        self.assertEqual(len(self.w.resources),2)
        self.assertEqual(a['name'],'part')
        self.assertEqual(a['requested_region']['name'],'part_a')
        history=self.s.k.acbs.agent.history(self.s.key)
        self.assertEqual(support_reference(history,None,'part_b',None,world=self.w)['result']['object_id'],b['object_id'])
        self.s.request.assert_not_awaited()

    async def test_partial_mask_coverage_not_box_iou(self):
        a=await self.locate(bounds=(10,2,30,35))
        s=a['match_candidates'][0]
        self.assertAlmostEqual(s['mask_coverage'],9/14)
        self.assertLess(s['mask_bbox_iou'],.5)
        self.assertEqual(a['track_id'],0)

    async def test_two_aliases_one_track(self):
        results=await asyncio.gather(self.locate(),self.locate('part_b'))
        self.assertCountEqual([v['status'] for v in results],['PASS','UNKNOWN'])
        self.assertIn('planner_alias_conflict',[v.get('reason') for v in results])
        self.s.request.assert_not_awaited()

    async def test_moved_object_old_frame_and_reassignment(self):
        before=await self.locate()
        self.publish([42,5])
        self.assertEqual((await self.locate())['reason'],'planner_alias_conflict')
        moved=await self.locate(x=48,bounds=(39,3,60,25))
        self.assertEqual(moved['object_id'],before['object_id'])
        self.assertNotEqual(moved['mask_ref'],before['mask_ref'])
        stale=await self.s.locate(dict(before=before['observation_id'],target=before['requested_region']))
        self.assertEqual(stale['reason'],'scene_changed_since_observation')

    async def test_ambiguous_masks_one_semantic_supplement(self):
        self.publish([6,7])
        self.s.request.side_effect=None
        self.s.request.return_value=dict(status='UNKNOWN',reason='ambiguous',sam3_inferences=1)
        a=await self.locate('part_c')
        self.assertEqual(a['status'],'UNKNOWN')
        self.assertEqual(len(a['match_candidates']),2)
        self.assertEqual(self.s.request.await_args.args[1]['target']['name'],'part')
        self.assertEqual((await self.locate('part_c'))['sam3_inferences'],0)
        self.s.request.assert_awaited_once()
        self.assertNotIn('part_c',self.w.categories)
        self.assertEqual(len(self.w.objects),2)

    async def test_stale_mask_cannot_win(self):
        self.publish([42])
        self.s.request.side_effect=None
        self.s.request.return_value=dict(status='UNKNOWN',reason='no_mask',sam3_inferences=1)
        result=await self.locate('part_c',29,(20,6,39,25))
        self.assertEqual(result['status'],'UNKNOWN')
        self.assertEqual([a['track_id'] for a in result['match_candidates']],[0])
        self.s.request.assert_awaited_once()

    async def test_conflicting_explicit_identity(self):
        b=await self.locate('part_b',29,(13,6,39,25))
        result=await self.s.locate(dict(before=self.fid,object_id=b['object_id'],
            target=dict(name='part_a',pixel=[12,15],bounds=[3,5,29,24])))
        self.assertEqual(result['reason'],'target_identity_conflict')
        self.s.request.assert_not_awaited()

    async def test_supplement_reuses_immutable_instance_by_true_mask_iou(self):
        import numpy as np
        from unittest.mock import patch
        self.publish([6,11])
        obj=next(v for v in self.w.objects.values() if v['track_id']==1)
        mask=self.w._array(self.fid,obj['instance']['mask_ref'],True)
        async def supplement(store,params):
            with patch.object(sys,'path',[str(Path(__file__).resolve().parents[1]/'agentic/adapters'),*sys.path]):
                from instance_geometry import plan
            return plan(store,params,lambda folder:(np.zeros(mask.shape),np.zeros(mask.shape+(3,))),
                        lambda image,region:mask)
        self.s.request.side_effect=supplement
        hit=await self.locate()
        self.assertEqual(hit['track_id'],1)
        self.assertEqual(hit['instance_id'],obj['instance']['instance_id'])
        self.assertEqual(len(self.w.objects),2)
        self.s.request.assert_awaited_once()

    def turn(self,*ops):
        with self.s.store.edit(self.s.key) as (_,row):
            return execution_outcome(row,self.w,ops)

    def lookup(self,name='part_a',result=None):
        return dict(capability='perception.locate',state='succeeded',params=dict(target=dict(
            name=name,pixel=[12,15],bounds=[3,5,29,24])),result=result or dict(status='UNKNOWN',reason='missing'))

    async def test_independent_target_survives_partial_unknown(self):
        found=self.lookup(result=await self.locate())
        missing=self.lookup('part_c')
        self.assertIsNone(self.turn(missing,found))
        self.assertIsNone(self.turn(missing,found))
        self.assertEqual(self.turn(found,missing)['code'],'execution_no_progress')

    async def test_first_alias_then_repeated_success_is_not_progress(self):
        base=await self.locate('part')
        self.assertIsNone(self.turn(self.lookup('part',base)))
        self.assertIsNone(self.turn(self.lookup('part',base)))
        bound=self.lookup(result=await self.locate())
        self.assertIsNone(self.turn(bound))
        self.assertIsNone(self.turn(bound))
        self.assertEqual(self.turn(bound)['code'],'execution_no_progress')

    def test_changing_only_alias_cannot_reset_stalls(self):
        self.assertIsNone(self.turn(self.lookup('part_c')))
        with self.s.store.edit(self.s.key) as (_,row):row['policy_revision']=4
        self.assertEqual(self.turn(self.lookup('part_d'))['code'],'execution_no_progress')

    def test_unseen_geometry_then_same_world_read(self):
        read=dict(capability='world.read',result=self.w.get_current_state())
        self.assertIsNone(self.turn(self.lookup()))
        self.assertIsNone(self.turn(read))
        self.assertIsNone(self.turn(self.lookup()))
        self.assertEqual(self.turn(read)['code'],'execution_no_progress')

    async def test_unknown_resolved_in_new_observation(self):
        self.assertIsNone(self.turn(self.lookup(result=await self.locate())))
        self.assertIsNone(self.turn(self.lookup()))
        self.publish([6,25])
        self.assertIsNone(self.turn(self.lookup(result=await self.locate())))
        self.assertNotIn('execution_block',self.s.store.read(self.s.key)['grasp_recovery'])

    async def test_checked_dag_progress_only_once(self):
        found=await self.locate()
        dag=dict(capability='grasp.plan',state='succeeded',owner=dict(source='dag_node'),
            params=dict(object_id=found['object_id']),result=dict(status='PASS',operation_plan=dict(candidate_id='c')))
        self.assertIsNone(self.turn(self.lookup('part_c')))
        self.assertIsNone(self.turn(dag))
        self.assertIsNone(self.turn(self.lookup('part_c')))
        dag['result']['operation_plan']['candidate_id']='changed'
        self.assertEqual(self.turn(dag)['code'],'execution_no_progress')
