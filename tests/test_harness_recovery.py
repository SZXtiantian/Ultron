import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
import test_immediate_release as existing
import test_harness_gateway as fixture
from agentic.execution.harness.autonomous import next_action, outcome, SUFFIX, bind
from agentic.execution.harness.gateway import Gateway
from agentic.execution.harness.runtime import Runtime
from agentic.execution.harness.replay import frame,history
from agentic.kernel.catalog import builtin
from agentic.sdk.errors import AgenticError

BASE=fixture.BASE


class Outcomes(unittest.TestCase):
    def test_dispatch(self):
        cmd=dict(kind='command',capability='robot.move_tip',state='failed')
        self.assertEqual(outcome(cmd)['next'],'DEVICE_UNCERTAIN')
        self.assertEqual(outcome(dict(cmd,result=dict(command_completed=True)))['status'],'FAILED')
        err=dict(details=dict(command_may_have_been_sent=False))
        self.assertEqual(outcome(dict(cmd,error=err))['status'],'REJECTED')
        self.assertEqual(outcome(dict(cmd,state='succeeded',result=dict(command_completed=True,status='UNKNOWN')))['next'],'WAITING_EVIDENCE')

    def test_payload(self):
        rel=dict(grip_operation_id='g',status='UNKNOWN')
        for uncertain,retreat,grip,expected in [
            (True,None,'g','DEVICE_UNCERTAIN'),(False,None,'g','WAITING_EVIDENCE'),
            (False,None,'bad','SAFE_HOLD'),(False,True,None,'RELEASED_UNVERIFIED'),
            (False,None,None,'PICK')]:
            self.assertEqual(next_action({},grip,rel,uncertain,retreat,1.),expected)


@unittest.skipUnless(BASE,'requires pinned SDK and archive')
class Recovery(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=fixture.GatewayTests.asyncSetUp

    async def root(self,item):
        store=self.k.acbs.store
        key=store.create('test','recovery','finish remaining targets',[],{})['acb_id']
        lease=store.acquire(key,'host',60)
        rt=Runtime(store,key,lease,BASE)
        self.addAsyncCleanup(rt.dispose)
        Gateway(rt,self.k,lambda row:item)
        await rt.start()
        self.response=lambda msgs: json.dumps(dict(action='transport' if
            json.loads(msgs[-1]['content'])['state']['status']=='REJECTED' else 'hold'))
        answer=await rt.run('Request a checked suffix or hold.')
        self.assertEqual(json.loads(answer['reply']),dict(action='transport'))
        self.assertEqual(store.read(key)['spent']['model_calls'],1)
        return rt

    async def test_archive(self):
        sys.path.insert(0,str(Path('agentic/adapters').resolve()))
        from instance_geometry import plan
        from rgbd_evidence import load_frame
        folder=Path(BASE).parent/'remaining-goals-v40/latest'
        last=history(folder)[-1]
        events=frame(folder,123)
        rel=next(v for k,v in reversed(events) if k=='relation' and v['predicate']=='held_by')
        plate=next(v for k,v in reversed(events) if k=='object' and v['category']=='plate')
        robot=next(v for k,v in reversed(events) if k=='robot')
        sample=rel['payload']
        check=last['error']['details']['plate_check']
        self.assertLess(check['overlap'],check['threshold'])
        self.assertEqual(next_action({},rel['grip_operation_id'],rel,False,None,robot['gripper_opening']),'TRANSPORT')
        await self.root(outcome(last,rel['grip_operation_id']))
        held=dict(payload=sample,grip_operation_id=rel['grip_operation_id'],candidate_id=rel['candidate'],
                  start_operation_id=robot['operation_id'],plate_overlap=check['threshold'])
        params=dict(operation='placement.plan',before=robot['artifact_id'],_held=held,
                    instance_id=sample['members'][0]['instance_id'],destination_id=plate['instance']['instance_id'],
                    _urdf=os.environ['ULTRON_TEST_WIDOWX_URDF'])
        def evaluate():
            return plan(folder/'runtime/var/data/photos',params,load_frame,None)
        prior=await asyncio.to_thread(evaluate)
        self.assertAlmostEqual(prior['plate_check']['overlap'],check['overlap'])
        held['replan_transport']=True
        result=await asyncio.to_thread(evaluate)
        print('Step 123',check['overlap'],result['reason'],result.get('placement_search'))
        self.assertEqual(result['status'],'UNKNOWN')
        self.assertEqual(result['reason'],'no_checked_remaining_path')

    async def test_checked_suffix(self):
        existing.ApertureAdmission.setUp(self)
        t=self.t
        denied=await existing.ApertureAdmission.opening(self,False)
        self.assertEqual(len(self.calls),0)
        await self.root(outcome(dict(capability=denied.capability,kind='command',
            state=denied.state,error=denied.error),'grip'))
        t.instance('item')
        pose=existing.transport.waypoint
        suffix=dict(t.plan,grip_operation_id='grip',start_operation_id='transit',
                    observation_id=t.w.robot['artifact_id'],resume_from=t.plan['transit'],
                    transit=pose(.26,.10),release=pose(.26,.07),retreat=pose(.26,.11),
                    open_steps=3,plate_destination=True,place_on_support=True)
        for key in ('inspection','contact','clearance'):
            suffix.pop(key)
        t.record('checked','placement.plan',dict(status='PASS',object_id='item',operation_plan=suffix))
        async def move(**params):
            self.calls.append(params)
            return dict(position_m=params['position_m'],target_position_m=params['position_m'],
                        orientation_xyzw=params['orientation_xyzw'],target_reached=True,
                        command_completed=True,frame_id='base',simulated=True,
                        steps_used=3)
        cap=builtin('robot.move_tip',('robot.arm',),move,simulated=True)
        t.k.catalog.capabilities[cap.name]=replace(cap,metadata=t.motion.metadata)
        row=t.store.read(t.owner)
        owner=t.k.acbs.agent.owner(row)
        from agentic.execution.harness.policy import motion
        source="""async def main(sdk,apps):
    plan = await sdk.invoke('operation.read',id='checked')
    p = plan['result']['operation_plan']""" + motion('transit') + """
    return {'advanced':m['target_reached']}"""
        graph=t.k.submit_graph(t.owner,source,owner)
        async def dispatch(node,n,params):
            return await t.k.acbs.agent.call(t.store.read(t.owner),
                t.k.acbs.agent.owner(t.store.read(t.owner),'dag_node',node,node),n['capability_id'],params)
        with patch.object(t.w,'check_scene_changes',return_value=None):
            result=await graph.run(dispatch,lambda g:None)
        self.assertEqual(result,{'advanced':True},graph.errors)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0]['position_m'],suffix['transit']['position_m'])

    async def test_remaining_after_verified_suffix(self):
        from agentic.execution.harness.autonomous import Supervisor
        from agentic.kernel.services.physical_evidence import recovery_book
        from agentic.execution.harness.policy import scene_input
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from agentic.config import private_write, Config
        from agentic.kernel.runtime import Kernel
        base=Path(BASE)
        scene=json.loads((base.parent/'remaining-goals-v40/latest/live-step0.json').read_text())
        config=self.k.config.root/'config/agentic.toml'
        native=(base.parent/'remaining-goals-v40/gen2/runtime/config/agentic.toml').read_text()
        import re
        local=re.search('base_url = "http://127.0.0.1:[^"]+"',config.read_text()).group()
        private_write(config,native.replace('base_url = "https://api.deepseek.com"',local))
        self.assertNotIn('https://api.deepseek.com',config.read_text())
        k=Kernel(Config(self.k.config.root))
        self.addAsyncCleanup(k.stop)
        state=scene_input(scene,'finish',0)
        store=k.acbs.store
        key=store.create('suffix','test','finish',[],{})['acb_id']
        lease=store.acquire(key,'host',60)
        goals=state['remaining']
        with store.edit(key,lease=lease) as (_,r):
            r.update(runtime_kind='harness',targets=goals,harness_episode=scene['episode_id'],
                     destination=state['destination'],deferred=[],handled=[],active_target=None)
            book=recovery_book(r,scene['episode_id'])
        self.response=lambda msgs:json.dumps(dict(order=json.loads(msgs[-1]['content'])['state']['remaining'],reason='available'))
        seen=[]
        async def execute(row,lease,decision):
            sid=row['active_target']
            self.assertIn(sid,decision['source'])
            seen.append(sid)
            with store.edit(key,lease=lease) as (_,r):
                r['grasp_recovery']['completed'][sid]=dict(destination=state['destination'],operation='fixture')
                if len(seen)==2:
                    world._ended=True
        world=SimpleNamespace(episode=scene['episode_id'],_ended=False,terminal_event=lambda owner:None,robot={'gripper_opening':1.},
            latest_perception_step=state['observed'],latest_device_step=state['step'],version=state['scene'],get_current_state=lambda:scene,
            require_current=AsyncMock(),pending_plate_retreat=lambda owner:None)
        world.operation_notice=k.world.operation_notice
        world.publish=k.world.publish
        world.on_operation=k.world.on_operation
        world.operation_started=k.world.operation_started if hasattr(k.world,'operation_started') else None
        with patch.object(k,'world',world),patch.object(k.acbs.agent,'execute',execute):
            await Supervisor(k.acbs,key,lease).run()
        self.assertEqual(seen,goals[:2])

    async def test_release_suffix(self):
        from agentic.execution.harness.autonomous import after_open
        from agentic.execution.native_ir import compile_graph
        existing.ApertureAdmission.setUp(self)
        ref=dict(operation='a'*32,destination='plate',retreat=True,open_confirmed=True)
        async def unused(**kwargs):raise AssertionError
        self.t.k.catalog.capabilities['robot.move_tip']=builtin('robot.move_tip',('robot.arm',),unused,simulated=True)
        graph=compile_graph(after_open(ref,'item','plate'),self.t.k.catalog.describe(),())
        self.assertEqual([v['capability_id'] for v in graph['nodes'].values() if v['kind']=='call'],
            ['operation.read','robot.move_tip','robot.snapshot','evidence.verify'])
        with self.assertRaises(ValueError):
            after_open(dict(ref,open_confirmed=False),'item','plate')


class CollisionAdvice(unittest.IsolatedAsyncioTestCase):
    def test_only_current_undispatched_rejection_can_be_reviewed(self):
        from agentic.execution.harness.autonomous import collision_review
        review=dict(reason='arm_collision',frame='frame',grip='grip',
                    blocker=dict(point_count=1,link='link',sample_index=0))
        robot=dict(artifact_id='frame')
        details=dict(command_may_have_been_sent=False,collision_review=review)
        cmd=dict(kind='command',capability='robot.move_tip',state='failed',error=dict(details=details))
        rejected=outcome(cmd,'grip')
        self.assertEqual(collision_review(rejected,'grip',robot),review)
        self.assertIsNone(collision_review(rejected,'other',robot))
        self.assertIsNone(collision_review(rejected,'grip',dict(artifact_id='old')))
        details['command_may_have_been_sent']=True
        self.assertIsNone(collision_review(outcome(cmd,'grip'),'grip',robot))

    async def test_review_is_advisory_and_cannot_clear_a_path(self):
        from agentic.execution.harness.autonomous import Supervisor, SUFFIX
        from unittest.mock import AsyncMock
        sup=Supervisor.__new__(Supervisor)
        sup.state={'review_collision':dict(reason='arm_collision')}
        sup.rt=AsyncMock()
        for action in ('transport','hold'):
            proposal=dict(action=action,assessment='possible_self_return')
            sup.rt.run.return_value=dict(reply=json.dumps(proposal))
            self.assertEqual(await sup.request('review'),proposal)
        sup.rt.run.return_value=dict(reply='{"action":"open","assessment":"possible_self_return"}')
        with self.assertRaises(AgenticError):
            await sup.request('review')
        sdk=AsyncMock()
        sdk.robot.snapshot.return_value=dict(artifact_id='now')
        sdk.placement.plan.return_value=dict(status='UNKNOWN',reason='no_checked_remaining_path')
        ns=dict(SOURCE='object',DESTINATION='plate')
        exec(SUFFIX,ns)
        self.assertEqual((await ns['main'](sdk,None))['stage'],'no_checked_remaining_path')
        sdk.robot.move_tip.assert_not_awaited()
        sdk.robot.set_gripper.assert_not_awaited()
