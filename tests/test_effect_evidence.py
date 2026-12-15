"""Verification failure must not permit the next command or replay a dispatched one."""
import unittest

from agentic.execution.native_ir import compile_graph
from agentic.kernel.taskgraph import TaskGraph
from agentic.kernel.services.physical_evidence import binding_for, sensor_verdict


class DepthVerificationTests(unittest.TestCase):
    def test_fingers(self):
        from agentic.kernel.services.physical_evidence import finger_evidence
        close=dict(target_opening=0., opening=.10, command_completed=True, stable=True)
        self.assertTrue(finger_evidence(close,.096,.097))
        self.assertFalse(finger_evidence(close,.05,.05))
        self.assertFalse(finger_evidence(dict(close,opening=.05),.08,.08))
        self.assertFalse(finger_evidence(close,.1,.12))
        self.assertFalse(finger_evidence(dict(close,opening=.3),.1,.1))
        self.assertFalse(finger_evidence(dict(close,stable=False),.1,.1))
        self.assertIsNone(finger_evidence(close,.1,None))

    def test_visual_protocol(self):
        from agentic.kernel.services.discovery import _visual_result
        message=dict(content='{"verdict":"yes","observation":"Held above the table."}')
        self.assertEqual(_visual_result(message,True)['verdict'],'yes')
        for invalid in (dict(message,finish_reason='length'),dict(content=''),dict(content='{}')):
            with self.assertRaises(ValueError):
                _visual_result(invalid,True)

    def test_counts_and_empty_fingers(self):
        from agentic.adapters.rgbd_evidence import occupancy_change, assess_grasp
        for after, verdict in [(20,'PASS'),(35,'PASS'),(36,'UNKNOWN'),(50,'UNKNOWN'),
                               (69,'UNKNOWN'),(70,'FAIL'),(90,'FAIL')]:
            self.assertEqual(assess_grasp(occupancy_change(100,after),True),verdict)
        for fingers in (False,None):
            self.assertEqual(assess_grasp(occupancy_change(100,0),fingers),'UNKNOWN')
            self.assertEqual(assess_grasp(False,fingers),'FAIL')
        self.assertIsNone(occupancy_change(11,0))
        self.assertTrue(occupancy_change(12,0))

    def test_native_sampling_and_unobservable_support(self):
        import tempfile
        import numpy as np
        from pathlib import Path
        from agentic.adapters.rgbd_evidence import assess
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            k=np.array([[500.,0.,50.],[0.,500.,50.],[0.,0.,1.]])
            tf=np.diag([1.,-1.,-1.,1.])
            tf[2,3]=1.
            target={'_inspection':dict(fingers_stopped_on_something=True)}
            args=dict(before='a',after='b',target=target,positions=[[0,0,.01],[0,0,.05]])
            def save(frame,n,intrinsics=k,center=None,missing=0,sparse=False,blank=False):
                folder=root/frame
                folder.mkdir(exist_ok=True)
                depth=np.ones((101,101))
                depth[45:55,45:55]=np.where(np.arange(100).reshape(10,10)<n,.99,1.)
                if missing:
                    depth[45:55,45:55].flat[100-missing:]=0.
                if sparse:
                    y,x=np.indices(depth.shape)
                    depth[np.hypot(y-50,x-50)>18]=0.
                if center is not None:depth[50,50]=center
                if blank:depth[:]=0.
                np.savez(folder/'rgbd.npz',depth_m=depth,intrinsics=intrinsics,base_from_camera=tf)
            save('a',100)
            for count,status in [(20,'PASS'),(50,'UNKNOWN'),(90,'FAIL')]:
                save('b',count)
                value=assess(root,args)
                self.assertEqual(value['status'],status)
                self.assertEqual(value['measurements']['count_before'],100)
                self.assertEqual(value['measurements']['count_after'],count)
            for n,remaining,u,expected in [(100,20,0,'PASS'),(100,20,1,'PASS'),(100,20,10,'PASS'),
                                   (100,20,15,'PASS'),(100,20,16,'UNKNOWN'),(100,0,80,'UNKNOWN'),
                                   (100,0,100,'UNKNOWN'),(100,80,1,'FAIL')]:
                with self.subTest(count=remaining,unavailable=u):
                    save('b',remaining,missing=u)
                    result=assess(root,args)
                    m=result['measurements']
                    self.assertEqual(result['status'],expected)
                    self.assertEqual(m['unavailable_source_rays'],u)
                    self.assertEqual(m['possible_occupancy_ratio'],(remaining+u)/n)
                    self.assertEqual(m['dense_raw_status'],'FAIL' if remaining==80 else 'PASS')
                    self.assertEqual(m['depth_status'],expected)
            for center in (0.,.90):
                save('b',20,center=center)
                value=assess(root,args)
                self.assertEqual(value['status'],'PASS')
                self.assertEqual(value['measurements']['unavailable_source_rays'],1)
            save('b',0)
            target['_inspection']['fingers_stopped_on_something']=False
            self.assertEqual(assess(root,args)['status'],'UNKNOWN')
            target['_inspection'].update(fingers_stopped_on_something=True,supplemental_transport_check=True)
            self.assertEqual(assess(root,args)['status'],'UNKNOWN')
            target['_inspection'].pop('supplemental_transport_check')
            save('a',100,sparse=True)
            save('b',100,sparse=True)
            value=assess(root,args)
            self.assertFalse(value['measurements']['support_valid_before'])
            self.assertFalse(value['measurements']['support_valid_after'])
            self.assertEqual(value['status'],'FAIL')
            save('b',100)
            value=assess(root,args)
            self.assertTrue(value['measurements']['support_mode_changed'])
            self.assertEqual(value['measurements']['dense_raw_status'],'PASS')
            self.assertEqual(value['status'],'FAIL')
            save('a',100)
            save('b',100,sparse=True)
            self.assertTrue(assess(root,args)['measurements']['support_mode_changed'])
            self.assertEqual(assess(root,args)['status'],'FAIL')
            for bad in (dict(blank=True),dict(intrinsics=k*2)):
                save('b',0,**bad)
                result=assess(root,args)
                self.assertEqual(result['status'],'UNKNOWN')
                self.assertIsNone(result['measurements']['object_gone'])
            save('b',0)
            self.assertEqual(assess(root,dict(args,positions=[[0,0,.01]]*2))['status'],'UNKNOWN')
            save('a',4)
            self.assertEqual(assess(root,args)['status'],'UNKNOWN')

    def test_missed_setpoint_requires_actual_lift(self):
        from types import SimpleNamespace as NS
        from agentic.kernel.services.discovery import Discovery
        cap=NS(metadata={'physical_contract':dict(device='ladder',role='cartesian',
            visual_retention_requires_inspection=True,inspection_axis=2,position_resolution_m=.005)})
        service=NS(catalog=NS(capabilities={'robot.move_tip':cap}),
                   kernel=NS(effects=NS(grip_operation=lambda *a:'close')))
        def op(i,name,ident,**r):
            return dict(id=ident,capability='robot.'+name,started_at=i,finished_at=i+.5,
                        state='succeeded',result=r)
        before=op(1,'snapshot','before',image_available=True,frame_id='main')
        contact=op(2,'move_tip','contact',position_m=[0,0,.02],target_reached=True)
        close=op(3,'set_gripper','close')
        lift=op(4,'move_tip','lift',position_m=[0,0,.06],target_reached=False,
                translation_error_m=.007,command_completed=True)
        after=op(5,'snapshot','after',frame_id='main')
        history=[before,contact,close,lift,after]
        self.assertEqual(Discovery.retention_reference(service,'owner',history,after),(before,close,lift))
        lift['result']['position_m'][2]=.02
        self.assertIsNone(Discovery.retention_reference(service,'owner',history,after))


class EvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_occupancy_does_not_identify_a_lifted_target(self):
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock
        from agentic.kernel.services.discovery import _occupancy_conflict
        cap=NS(metadata=dict(physical_contract=dict(position_resolution_m=.005)))
        src=dict(center_m=[.20,.11,.019],canonical_object_id='item',observation_id='before')
        dst=dict(src,center_m=[.19,.11,.040],observation_id='after')
        world=NS(kernel=NS(catalog={'robot.move_tip':cap}),require_current=AsyncMock(),
                 measurement=lambda oid,frame=None:src if frame else dst)
        m=dict(opening_after_lift=.0898,before_artifact_id='before',after_artifact_id='after')
        fail=dict(status='FAIL',reason='source_still_occupied')
        async def conflict(result=fail):
            return await _occupancy_conflict(world,{},'item',m,result)
        self.assertFalse(await conflict(dict(fail,reason='confirmed_loss')))
        self.assertFalse(await conflict(dict(fail,status='PASS')))
        world.require_current.assert_not_awaited()
        self.assertTrue(await conflict())
        self.assertEqual(fail['status'],'FAIL')
        dst['canonical_object_id']='other'
        self.assertFalse(await conflict())
        dst.update(canonical_object_id='item',observation_id='old')
        self.assertFalse(await conflict())
        dst.update(observation_id='after',center_m=[.19,.11,.019])
        self.assertFalse(await conflict())
        m['opening_after_lift']=0.
        dst['center_m'][2]=.04
        self.assertFalse(await conflict())

    async def test_native_geometry_can_scale_measured_coordinates(self):
        from agentic.execution.policy import validate
        from agentic.sdk.errors import AgenticError
        source = """async def main(sdk, apps):
    pose = await sdk.robot.arm_pose()
    return 0.25 * pose['position_m'][0]
"""
        graph = TaskGraph(compile_graph(source, [{'name':'robot.arm_pose'}]))
        async def dispatch(key, node, params):
            return {'position_m':[0.4, 0, 0]}
        self.assertAlmostEqual(await graph.run(dispatch, lambda g: None), 0.1)
        with self.assertRaises(AgenticError):
            validate(source)
        from agentic.kernel.taskgraph import scalar_product
        for value in ('arm', [0], True, float('nan'), 10**40):
            with self.assertRaises(AgenticError):
                scalar_product(value, 2)

    async def test_malformed_verifier_result_keeps_transport_pending(self):
        graph = self.graph()
        calls = []
        async def dispatch(key, node, params):
            calls.append(node['capability_id'])
            return {'verified':False}
        await graph.run(dispatch, lambda g: None)
        self.assertEqual(calls, ['robot.move','evidence.verify'])
        self.assertEqual(next(iter(graph.evidence_wait.values()))['result']['status'], 'UNKNOWN')

    async def test_kernel_refreshes_owned_camera_and_continues_same_revision(self):
        import tempfile
        import time
        from dataclasses import replace
        from pathlib import Path
        from uuid import uuid4
        from agentic.config import Config, initialize
        from agentic.kernel.runtime import Kernel
        with tempfile.TemporaryDirectory() as directory:
            kernel = Kernel(Config(initialize(Path(directory))))
            await kernel.start()
            try:
                agent = kernel.acbs.agent
                store = kernel.acbs.store
                task = store.create(uuid4().hex, uuid4().hex, 'Inspect the item', [], {'model_calls':4})
                key = task['acb_id']
                lease = store.acquire(key, 'verification-test', 60)
                photos = []
                async def camera():
                    frame = uuid4().hex
                    photos.append(frame)
                    stamp = time.time()
                    return dict(simulated=True, image_available=True, artifact_id=frame,
                                image_path=frame+'.jpg', metadata_path=frame+'.json', width=1, height=1,
                                frame_id='test-camera', topic='test', acquired_at=stamp, requested_at=stamp,
                                received_age_s=0, encoding='jpeg')
                async def verify(artifact_id):
                    op = next(o for o in agent.history(key)
                              if (o['result'] or {}).get('artifact_id') == artifact_id)
                    return dict(status='UNKNOWN' if artifact_id == photos[0] else 'PASS',
                                source_operation_id=op['id'], artifact_ids=[artifact_id])
                real_verifier = kernel.catalog.get('evidence.verify')
                for name, handler in [('robot.snapshot', camera), ('evidence.verify', verify)]:
                    kernel.catalog.capabilities[name] = replace(kernel.catalog.get(name), handler=handler)
                source = """async def main(sdk, apps):
    await sdk.robot.move(distance_m=0.01)
    pic = await sdk.robot.snapshot()
    await sdk.evidence.verify(artifact_id=pic['artifact_id'])
    return await sdk.system.info()
"""
                await agent.execute(store.read(key), lease, {'source':source})
                row = store.read(key)
                ops = agent.history(key)
                self.assertEqual([o['capability'] for o in ops],
                                 ['robot.move','robot.snapshot','evidence.verify','robot.snapshot',
                                  'evidence.verify','system.info'])
                self.assertEqual(len(set(photos)), 2)
                self.assertEqual(row['graph_revision'], 1)
                self.assertEqual(row['spent']['recoveries'], 1)
                self.assertEqual(row['spent']['model_calls'], 0)
                self.assertFalse(row['execution_state']['evidence_wait'])
                self.assertEqual(ops[2]['owner']['node_id'], ops[4]['owner']['node_id'])
                # Invoke the installed verifier under an exhausted shared ledger.
                # No provider transport may start, and the receipt keeps the frame ID.
                from agentic.execution.acb.ledger import charge
                kernel.catalog.capabilities['evidence.verify'] = real_verifier
                with store.edit(key, lease=lease) as (_, current):
                    charge(current, model_calls=current['budget']['model_calls'])
                owner = agent.owner(row, call='final-check')
                receipt = await agent.call(row, owner, 'evidence.verify',
                                           {'artifact_id':photos[-1], 'methods':['vlm']})
                self.assertEqual((receipt['status'], receipt['reason']), ('UNKNOWN', 'budget'))
                self.assertIn(photos[-1], receipt['artifact_ids'])
                self.assertEqual(receipt['source_operation_id'], ops[3]['id'])
                self.assertFalse(kernel.models.requests)
            finally:
                await kernel.stop()

    async def test_visual_retention_without_measured_inspection_cannot_consume_model_or_release_transfer(self):
        import tempfile
        import time
        from dataclasses import replace
        from pathlib import Path
        from uuid import uuid4
        from agentic.config import Config, initialize
        from agentic.kernel.runtime import Kernel
        with tempfile.TemporaryDirectory() as directory:
            kernel=Kernel(Config(initialize(Path(directory))))
            await kernel.start()
            try:
                agent,store=kernel.acbs.agent,kernel.acbs.store
                task=store.create(uuid4().hex,uuid4().hex,'Check the held item',[],{})
                store.acquire(task['acb_id'],'retention-inspection-test',60)
                task=store.read(task['acb_id'])
                caps=kernel.catalog.capabilities
                contract=dict(role='aperture',device='test',visual_retention_requires_inspection=True)
                async def close(opening,duration_s=1):
                    return dict(opening=0.4,target_reached=False,command_completed=True,simulated=True,
                                backend='ladder',acquired_at=time.time())
                async def camera():
                    stamp=time.time()
                    frame=uuid4().hex
                    return dict(simulated=True,image_available=True,artifact_id=frame,
                                image_path=frame+'.jpg',metadata_path=frame+'.json',width=1,height=1,
                                frame_id='test-camera',topic='test',acquired_at=stamp,requested_at=stamp,
                                received_age_s=0,encoding='jpeg')
                caps['robot.set_gripper']=replace(caps['robot.set_gripper'],metadata={'physical_contract':contract},handler=close)
                caps['robot.snapshot']=replace(caps['robot.snapshot'],handler=camera)
                owner=agent.owner(task,call='check')
                await agent.call(task,owner,'robot.set_gripper',{'opening':0.0})
                photo=await agent.call(task,owner,'robot.snapshot',{})
                result=await agent.call(task,owner,'evidence.verify',dict(effect='payload_held',target='item',
                                        artifact_id=photo['artifact_id'],methods=['vlm']))
                self.assertEqual((result['status'],result['reason']),('UNKNOWN','inspection_motion_missing'))
                self.assertFalse(result['verified'])
                self.assertNotIn('llm.chat',[op['capability'] for op in agent.history(task['acb_id'])])
            finally:
                await kernel.stop()

    def test_visual_absence_and_occlusion_do_not_establish_loss(self):
        from agentic.kernel.services.physical_evidence import retention_verdict
        separation=dict(verdict="no",identified=True,visibility="clear",conflict=False,
                        observation="Target on support, visible apart from raised jaws",basis="visible_target_separated")
        self.assertEqual(retention_verdict(separation),"FAIL")
        for update in (dict(visibility="occluded"),dict(identified=False),dict(conflict=True),
                       dict(basis="inconclusive"),dict(verdict="yes")):
            self.assertEqual(retention_verdict({**separation,**update}),"UNKNOWN")
        self.assertEqual(retention_verdict(dict(verdict="no",observation="mask missing")),"UNKNOWN")
        self.assertEqual(retention_verdict(dict(verdict="yes",opening=.2)),"UNKNOWN")
        self.assertEqual(retention_verdict({**separation,"basis":"lifted_with_gripper","verdict":"yes",
            "visibility":"partial","observation":"Identifiable ends moved up with jaws and cleared support"}),"PASS")

    def test_previous_assessments_belong_to_object_and_closure(self):
        from agentic.kernel.services.physical_evidence import grip_context
        def op(name,number,**result):
            return dict(id=str(number),capability=name,started_at=number,finished_at=number+.1,
                        state='succeeded',result=result)
        contact=op('robot.move_tip',1,target_reached=True,position_m=[0,0,.01])
        close=op('robot.set_gripper',2,command_completed=True,opening=.2,stable=True)
        lift=op('robot.move_tip',3,target_reached=True,position_m=[0,0,.06])
        prior=[op('evidence.verify',i,effect='payload_held',status='PASS',object_id=obj,
                  active_references=dict(grip_operation_id=g))
               for i,(obj,g) in enumerate([('a','other'),('b','2'),('a','2')],4)]
        history=[contact,close,lift,*prior]
        binding=(op('perception.locate',0),dict(object_id='a',instance_id='aa'))
        context=grip_context(history,binding,close,lift,op('robot.snapshot',8))
        self.assertEqual([e['operation_id'] for e in context['earlier_verifications']],['6'])
        self.assertEqual(context['contact']['position_m'],[0,0,.01])
        self.assertEqual(context['inspection']['position_m'],[0,0,.06])

    def test_unknown_retains_verified_history_but_does_not_authorize_open(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from types import SimpleNamespace
        from agentic.kernel.effects import EffectState
        from agentic.execution.acb.store import ControlStore
        from agentic.sdk.errors import AgenticError
        with TemporaryDirectory() as root:
            effects=EffectState(ControlStore(Path(root)/'db'),lambda d:d)
            with effects.store.transaction() as db:
                effects.save(db,'ladder',dict(verified=True,owner='a',grip_operation='g',opening=.2))
            effects.invalidate_retention('a','g',uncertain=True)
            with effects.store.connection() as db:
                self.assertTrue(effects.state(db,'ladder')['verified'])
            cap=SimpleNamespace(metadata={'physical_contract':dict(device='ladder',role='aperture')})
            op=SimpleNamespace(task_id='a',id='open')
            with self.assertRaises(AgenticError):effects.before(op,cap,{'opening':1.})
            effects.invalidate_retention('a','g')
            effects.before(op,cap,{'opening':1.})

    def graph(self):
        source="""async def main(sdk, apps):
    await sdk.robot.move(0.01)
    v = await sdk.evidence.verify(artifact_id='frame', effect='payload_held', target='item')
    await sdk.robot.move(0.02)
    return v
"""
        return TaskGraph(compile_graph(source,[{'name':'robot.move'},{'name':'evidence.verify'}]))

    async def test_unknown_checkpoint_resumes_only_verification(self):
        graph=self.graph()
        calls=[]
        async def dispatch(key,node,params):
            calls.append((node['capability_id'],params))
            if node['capability_id']=='evidence.verify':
                return {'status':'PASS' if params['artifact_id']=='fresh' else 'UNKNOWN'}
            return {'command_completed':True}
        await graph.run(dispatch,lambda g:None)
        self.assertEqual([name for name,_ in calls],['robot.move','evidence.verify'])
        persisted=graph.snapshot()
        restored=TaskGraph(graph.graph)
        restored.restore(persisted)
        self.assertEqual(restored.evidence_wait,graph.evidence_wait)
        key=next(iter(restored.evidence_wait))
        values=list(restored.evidence_wait[key]['inputs'])
        values[restored.nodes[key]['names'].index('artifact_id')]='fresh'
        restored.retry_evidence(key,values)
        after_restart=TaskGraph(graph.graph)
        after_restart.restore(restored.snapshot())
        outcome=await after_restart.run(dispatch,lambda g:None)
        self.assertEqual(outcome,{'status':'PASS'})
        self.assertEqual([name for name,_ in calls],['robot.move','evidence.verify','evidence.verify','robot.move'])
        self.assertEqual(after_restart.revision,1)

    async def test_fail_blocks_transport_even_without_policy_guard(self):
        graph=self.graph()
        calls=[]
        async def run(key,node,params):
            calls.append(node['capability_id'])
            return {'status':'FAIL','reason':'target_remains_at_source_after_inspection'}
        await graph.run(run,lambda g:None)
        self.assertEqual(calls,['robot.move','evidence.verify'])
        self.assertIn('BLOCKED',graph.states.values())

    def test_receipt_requires_declared_and_current_device_feedback(self):
        self.assertEqual(sensor_verdict({'opening':.4,'target_reached':False},{},'x')[0],'UNKNOWN')
        fields={'contact':'contact','object_id':'instance','slip':'slip'}
        for feedback,expected in [({'contact':True,'instance':'x'},'PASS'),
                                  ({'contact':True,'instance':'y'},'FAIL'),({'slip':True},'FAIL'),
                                  ({'contact':False},'FAIL'),({'contact':True},'UNKNOWN')]:
            self.assertEqual(sensor_verdict(feedback,fields,'x')[0],expected)

    def test_ambiguous_instance_name_is_not_bound(self):
        candidates=[dict(name=n,artifact_id='frame',state='BOUND') for n in ('blue block','green block')]
        op=dict(capability='evidence.bind_targets',state='succeeded',id='id',result={'bindings':candidates})
        self.assertIsNone(binding_for([op],'block'))
        self.assertIsNone(binding_for([op],'green block','old'))
        self.assertEqual(binding_for([op],'green block')[1],candidates[1])

    def test_instance_reference_resolves_to_measured_label_and_anchor(self):
        from agentic.kernel.services.physical_evidence import binding_for
        key='a'*32
        photo=dict(capability='robot.snapshot',state='succeeded',id='camera',result={'image_available':True,'artifact_id':'f'})
        locate=dict(capability='perception.locate',state='succeeded',id='loc',result=dict(
            status='PASS',object_id='b'*32,instance_id=key,observation_id='f',name='tool',
            region={'pixel':[5,7],'bounds':[1,2,9,10],'name':'tool'}))
        self.assertEqual(binding_for([photo,locate],key)[1]['name'],'tool')
        self.assertEqual(binding_for([photo,locate],'tool',instance_id=key)[1]['source_operation_id'],'camera')
        self.assertIsNone(binding_for([photo,locate],'different tool',instance_id=key))

