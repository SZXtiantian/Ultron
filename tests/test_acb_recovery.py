"""Crash-boundary tests use independent SQLite connections and a retained fake Kernel ledger."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from agentic.execution.acb.agent import ExecutionAgent
from agentic.execution.acb.manager import ACBManager
from agentic.execution.acb.store import ControlStore
from agentic.execution.acb.ledger import charge
from agentic.sdk.errors import AgenticError


class DaemonCrash(unittest.IsolatedAsyncioTestCase):
    async def test_killed_daemon_after_mock_motion_does_not_replay_worker(self):
        from agentic.config import Config,initialize
        from agentic.execution.compiler import compile_artifact
        from agentic.execution.runtime import python_command
        from agentic.protocol.transport import Transport
        with tempfile.TemporaryDirectory() as folder:
            root=initialize(Path(folder))
            self.assertEqual(Config(root).robot['backend'],'mock')
            store=ControlStore(root/'var/data/acb')
            key=store.create('crash','request','move once',['verified'],{})['acb_id']
            script="async def main(sdk, apps):\n    await sdk.robot.move(0.01)\n    await sdk.system.sleep(15)\n    return True"
            from agentic.kernel.catalog import Catalog
            from agentic.kernel.bootstrap import Components
            from agentic.execution.native_ir import compile_graph
            from agentic.kernel.taskgraph import TaskGraph
            graph=TaskGraph(compile_graph(script,Components(Config(root)).catalog.describe()))
            with store.edit(key) as (db,row):
                row.update(policy=script,graph_revision=1,policy_revision=1,current_policy_revision=1,
                           execution_state=graph.snapshot(),agent_phase='EXECUTING')
            processes=[]
            async def start():
                process=await asyncio.create_subprocess_exec(*python_command('agentic.kernel.server'),'--root',str(root),
                    stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
                processes.append(process)
                for _ in range(300):
                    try:
                        endpoint=json.loads((root/'var/run/kernel.json').read_text())
                        admin=Transport(endpoint)
                        if (await admin.request('health'))['pid']==process.pid:return process,admin
                    except (OSError,ValueError,AgenticError):
                        pass
                    await asyncio.sleep(.025)
                self.fail('Temporary mock daemon did not start')
            try:
                old,admin=await start()
                for _ in range(500):
                    operations=await admin.request('acb_operations',acb_id=key)
                    if any(op['capability']=='robot.move' and op['state']=='succeeded' for op in operations):
                        break
                    await asyncio.sleep(.02)
                else:self.fail('Mock move was not observed')
                old.kill()
                await old.wait()
                new,admin=await start()
                for _ in range(600):
                    if store.read(key)['status']=='WAITING_HUMAN':break
                    await asyncio.sleep(.03)
                self.assertEqual(store.read(key)['status'],'WAITING_HUMAN')
                operations=await admin.request('acb_operations',acb_id=key)
                self.assertEqual(len([op for op in operations if op['capability']=='robot.move']),1)
                self.assertEqual([r['acb_id'] for r in await admin.request('acb_list',conversation_id='crash')],[key])
                self.assertEqual(store.read(key)['current_policy_revision'],1)
                await admin.request('shutdown')
                await asyncio.wait_for(new.wait(),5)
            finally:
                for process in processes:
                    if process.returncode is None:
                        process.kill()
                        await process.wait()

SOURCE="async def main(sdk, apps):\n    return await apps.run('transfer', item='spoon')"
CAPS=[{'name':'robot.'+x} for x in ('arm_pose','gripper_state','point_cloud','get_joint_state')]
APPS=[dict(id='transfer',parameters=['item'],execution={'inspection_mode':'inspect'})]


class FakeKernel:
    def __init__(self):
        self.model_calls=0
        self.tasks={}
        self.intents={}
        self.cancelled=[]
        self.isolated=False

    def catalogs(self):return CAPS,APPS
    def prompt(self,row):return []
    def quarantine(self):return self.isolated
    async def plan(self,row,messages,max_tokens):
        self.model_calls+=1
        return dict(content=json.dumps(dict(source=SOURCE,criteria=['spoon on plate'])))
    def lookup(self,row,request):return self.intents.get(request)
    def submit(self,row,child,source,inspect):
        request=child['observation_request_id'] if inspect else child['sub_acb_id']
        assert request not in self.intents, 'Physical dispatch repeated'
        key=str(len(self.tasks)+1)
        self.intents[request]=key
        self.tasks[key]=dict(done=False,acb={'state':'running'})
        return key
    def report(self,key):return self.tasks[key]
    def cancel(self,key):self.cancelled.append(key)


class Recovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db=ControlStore(self.temp.name)
        self.backend=FakeKernel()
        row=self.db.create('cli','req','serve',['spoon on plate'],{})
        self.key=row['acb_id']
        self.restart()

    def restart(self):
        if hasattr(self,'lease'):
            with self.db.edit(self.key,lease=self.lease) as (_,row):
                row['lease_until']=0
        self.db=ControlStore(self.temp.name)
        self.agent=ExecutionAgent(self.db,self.backend)
        self.lease=self.db.acquire(self.key,'new-runner',10)

    async def tick(self):await self.agent.tick(self.key,self.lease)
    def parent(self):return self.db.read(self.key)
    def child(self):return self.db.child(self.parent()['current_execution_id'])

    async def prepared(self):
        await self.tick()
        await self.tick()

    async def running(self):
        await self.prepared()
        await self.tick()

    async def test_restart_before_plan_after_generation_before_submit_and_during_worker(self):
        self.restart()
        await self.tick()
        self.assertEqual(self.parent()['draft'],SOURCE)
        self.restart()
        await self.tick()
        self.assertEqual(self.child()['checkpoint'],'prepared')
        self.restart()
        await self.tick()
        self.restart()
        await self.tick()
        self.assertEqual(self.child()['kernel_task_id'],'1')
        self.assertEqual((self.backend.model_calls,len(self.backend.tasks)),(1,1))

    async def test_crash_in_submit_gap_reconnects_without_resending(self):
        await self.prepared()
        with self.db.edit(self.key,lease=self.lease) as (db,row):
            child=self.child()
            self.agent.dispatch(row,db,child,False)
        self.backend.submit(row,child,SOURCE,False)
        self.restart()
        await self.tick()
        self.assertEqual(self.child()['kernel_task_id'],'1')
        self.assertEqual(len(self.backend.tasks),1)

    async def test_unacknowledged_dispatch_never_replays(self):
        await self.prepared()
        with self.db.edit(self.key,lease=self.lease) as (db,row):
            self.agent.dispatch(row,db,self.child(),False)
        self.restart()
        with self.assertRaisesRegex(AgenticError,'uncertain_dispatch'):
            await self.tick()
        self.assertFalse(self.backend.tasks)

    async def test_physical_effect_with_missing_result_demands_fresh_observation(self):
        await self.running()
        self.backend.tasks['1']=dict(done=True,acb=dict(state='interrupted'),report=dict(ok=False))
        self.restart()
        await self.tick()
        self.assertEqual(self.parent()['status'],'RECONCILING')
        await self.tick()
        self.assertIn('robot.gripper_state',self.child()['observation_source'])
        self.backend.tasks['2']=dict(done=True,acb=dict(state='succeeded'),report=dict(ok=True,result={'pose':0}))
        await self.tick()
        self.assertEqual(self.parent()['status'],'WAITING_HUMAN')
        self.assertEqual(self.backend.model_calls,1)
        self.assertEqual(len(self.db.children(self.key)),1)

    async def test_cancel_waits_for_cleanup_and_respects_uncertain_stop(self):
        await self.running()
        with self.db.edit(self.key) as (_,row):row['desired']='CANCELLED'
        await self.tick()
        self.assertEqual(self.backend.cancelled,['1'])
        self.assertNotEqual(self.parent()['status'],'CANCELLED')
        self.backend.isolated=True
        self.backend.tasks['1']=dict(done=True,acb={'state':'cleanup_failed'},report={'ok':False})
        await self.tick()
        self.assertEqual(self.parent()['status'],'WAITING_HUMAN')

    async def test_request_pause_blocks_dispatch_and_cancel_at_checkpoint(self):
        await self.prepared()
        with self.db.edit(self.key) as (_,row):row['desired']='PAUSED'
        await self.tick()
        self.assertEqual(self.parent()['status'],'PAUSED')
        self.assertFalse(self.backend.tasks)
        with self.db.edit(self.key) as (_,row):row['desired']='CANCELLED'
        await self.tick()
        self.assertEqual(self.child()['status'],'CANCELLED')

    def test_all_budget_dimensions_are_atomic(self):
        for name in self.parent()['spent']:
            with self.assertRaisesRegex(AgenticError,'budget'),self.db.edit(self.key) as (_,row):
                row['budget'][name]=1
                charge(row,**{name:2})
        self.assertFalse(any(self.parent()['spent'].values()))
        with self.assertRaisesRegex(AgenticError,'deadline'),self.db.edit(self.key) as (_,row):
            row['deadline']=0
            charge(row)

    def test_queued_replacement_is_atomic_and_scoped(self):
        with self.assertRaisesRegex(AgenticError,'already_started'):
            self.db.create('other','r2','other',[],{},replace=self.key)
        new=self.db.create('cli','r2','replacement',[],{},replace=self.key)
        self.assertEqual(new,self.db.create('cli','r2','replacement',[],{},replace=self.key))
        self.assertEqual(self.parent()['status'],'CANCELLED')

    async def test_forged_policy_result_cannot_verify_goal(self):
        await self.running()
        self.backend.tasks['1']=dict(done=True,acb=dict(state='succeeded'),report=dict(ok=True,
            result=dict(effect_verified=True,criterion='spoon on plate',evidence_refs=['invented'])))
        await self.tick()
        self.assertEqual(self.parent()['status'],'WAITING_HUMAN')
        self.assertFalse(self.parent()['verified_progress'])

    async def test_replan_cannot_repeat_a_completed_binding(self):
        await self.prepared()
        with self.db.edit(self.key) as (_,row):
            row.update(current_execution_id=None,draft=SOURCE,remaining_bindings=[['transfer',{'item':'carrot'}]])
        with self.assertRaisesRegex(AgenticError,'repeated binding'):
            await self.tick()
        self.assertFalse(self.backend.tasks)

    async def test_memory_migration_preserves_old_parent_and_independent_review(self):
        from agentic.execution.acb.memory import AgentMemory, SkillReview, SkillPromotion
        with self.db.transaction() as db:
            db.execute('DROP TABLE memory')
            db.execute('PRAGMA user_version=1')
        upgraded=ControlStore(self.temp.name)
        self.assertEqual(upgraded.read(self.key)['original_goal'],'serve')
        memory=AgentMemory(upgraded)
        await memory.record_decision(self.key,dict(reason='review required'))
        hits=await memory.retrieve_experience('review','TASK',acb_id=self.key)
        self.assertEqual(len(hits),1)
        with self.assertRaises(ValueError):
            SkillReview('c','engineer','engineer',True,('pass',))
        with self.assertRaises(ValueError):
            SkillPromotion(SkillReview('c','reviewer','engineer',False,('fail',)),'ROBOT')

    async def test_restarted_runner_recovers_checkpoint_with_stable_logical_agent(self):
        await self.running()
        self.restart()
        with self.db.edit(self.key,lease=self.lease) as (_,row):row['lease_until']=0
        config=SimpleNamespace(root=Path(self.temp.name)/'runtime',robot={})
        manager=ACBManager(SimpleNamespace(config=config))
        manager.store=self.db
        manager.agent=self.agent
        before=self.parent()
        manager.start()
        try:
            for _ in range(100):
                if self.parent()['agent_epoch']>before['agent_epoch']:break
                await asyncio.sleep(.02)
            self.assertGreater(self.parent()['agent_epoch'],before['agent_epoch'])
            self.assertEqual(self.parent()['agent_id'],before['agent_id'])
            self.assertEqual(len(self.backend.tasks),1)
        finally:
            await manager.stop()

    async def test_api_schemas_scope_revision_pause_resume_and_cancel(self):
        root=Path(self.temp.name)/'api'
        from unittest.mock import AsyncMock
        manager=ACBManager(SimpleNamespace(config=SimpleNamespace(root=root,robot={}),tasks=SimpleNamespace(),scheduler=SimpleNamespace(close_task=AsyncMock())))
        # Run ticks explicitly so the test controls the checkpoint boundary.
        manager.wake=lambda row:None
        async def api(method,**p):return await manager.dispatch(method,p)
        parent=await api('acb_create',goal='inspect',conversation_id='user',request_id='key')
        key=parent['acb_id']
        parent=await api('acb_update',acb_id=key,revision=1,patch={'acceptance_criteria':['verified']})
        self.assertEqual(parent['acceptance_criteria'],['verified'])
        with self.assertRaisesRegex(AgenticError,'conflict'):
            await api('acb_update',acb_id=key,revision=1,patch={'acceptance_criteria':['other']})
        with self.assertRaisesRegex(AgenticError,'unauthorized'):
            await api('acb_read',acb_id=key,conversation_id='other')
        with self.assertRaisesRegex(AgenticError,'arguments'):
            await api('acb_events',acb_id=key,cursor=-1)
        await api('acb_pause',acb_id=key)
        self.assertEqual((await api('acb_read',acb_id=key))['status'],'PAUSED')
        await api('acb_resume',acb_id=key)
        await api('acb_cancel',acb_id=key)
        self.assertEqual((await api('acb_read',acb_id=key))['status'],'CANCELLED')
