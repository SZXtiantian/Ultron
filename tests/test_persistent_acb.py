"""ACB acceptance with a simulated RGB-D table, real Worker processes and a local model stub."""
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from agentic.adapters.robot_mock import MockRobot
from agentic.config import Config, initialize, private_write
from agentic.execution.acb.client import ACBClient
from agentic.execution.acb.contracts import DORMANT
from agentic.execution.acb.store import ControlStore
from agentic.execution.compiler import compile_artifact, execute
from agentic.execution.dag import readiness
from agentic.kernel.runtime import Kernel
from agentic.protocol.transport import Transport
from agentic.sdk.errors import AgenticError

GOAL='把桌面上的胡萝卜和勺子都放进白色盘子。'
# The fixture represents the carrot and spoon by unique red and green RGB-D clusters.
# The white plate has two known support points on the same calibrated table plane.
PLATE={'red':[.24,-.035,.0506],'green':[.24,-.012,.0506]}
PLATE_CENTER=(.24,-.024)
PLATE_RADIUS=.032
OBJECT={'red':'carrot','green':'spoon'}
CRITERIA=['placed:'+color+'@'+','.join(format(v,'.5f') for v in p) for color,p in PLATE.items()]


class Table(MockRobot):
    def __init__(self,config):
        super().__init__(config)
        self.pulses['10']=150
        self.origin={'red':[.20,0.,.0506],'green':[.24,.06,.0506]}
        self.points={k:list(v) for k,v in self.origin.items()}
        self.held=None
        self.grasps=Counter()
        self.failures=2

    async def set_gripper(self,opening,duration_s=.8,expected_pulses=None):
        result=await super().set_gripper(opening,duration_s,expected_pulses)
        pos=(await self.arm_pose())['position_m']
        if opening==0.:
            nearest=min(self.points,key=lambda c:math.dist(pos,self.points[c]))
            if math.dist(pos,self.points[nearest])<.015:
                self.grasps[OBJECT[nearest]]+=1
                if nearest!='green' or self.grasps['spoon']>self.failures:
                    self.held=nearest
                    self.offset=[p-q for p,q in zip(self.points[nearest],pos)]
        elif self.held:
            self.points[self.held]=[p+o for p,o in zip(pos,self.offset)]
            self.held=None
        return result

    async def gripper_state(self):
        value=await super().gripper_state()
        if self.held:value['opening']=.2
        return value

    async def point_cloud(self,frame='sensor'):
        cloud=await super().point_cloud(frame)
        path=Path(cloud['points_path'])
        if self.held:
            pos=(await self.arm_pose())['position_m']
            self.points[self.held]=[p+o for p,o in zip(pos,self.offset)]
        data=bytearray()
        for x,y,z,r,g,b in struct.iter_unpack('<fffBBB',path.read_bytes()):
            color={(255,0,0):'red',(0,255,0):'green'}.get((r,g,b))
            xyz=[x,y,z]
            if color:
                xyz=[v+p-o for v,p,o in zip(xyz,self.points[color],self.origin[color])]
            data.extend(struct.pack('<fffBBB',*xyz,r,g,b))
        for i in range(-16,17):
            for j in range(-16,17):
                if math.hypot(i*.002,j*.002)<=PLATE_RADIUS:
                    data.extend(struct.pack('<fffBBB',PLATE_CENTER[0]+i*.002,PLATE_CENTER[1]+j*.002,.048,255,255,255))
        path.write_bytes(data)
        cloud['point_count']=len(data)//15
        Path(cloud['metadata_path']).write_text(json.dumps(cloud),encoding='utf-8')
        return cloud


class LedgerTests(unittest.TestCase):
    def test_concurrent_acquisition_cursor_and_fencing(self):
        with tempfile.TemporaryDirectory() as directory:
            store=ControlStore(directory)
            args=('chat','r','goal',['g'],{})
            row=store.create(*args)
            self.assertEqual(row,ControlStore(directory).create(*args))
            with self.assertRaises(AgenticError):
                store.create('chat','r','other',['g'],{})
            key=row['acb_id']
            def acquire(i):
                try:return store.acquire(key,str(i),30)
                except AgenticError:return None
            with ThreadPoolExecutor(2) as pool:
                leases=[v for v in pool.map(acquire,[1,2]) if v]
            self.assertEqual(len(leases),1)
            with store.edit(key,lease=leases[0]) as (_,current):
                current['lease_until']=0
            new=store.acquire(key,'next',30)
            self.assertGreater(new[1],leases[0][1])
            with self.assertRaises(AgenticError),store.edit(key,lease=leases[0]):
                pass
            with self.assertRaises(AgenticError),store.edit(key,revision=1):
                pass
            cursor=store.events(key,limit=1)['cursor']
            self.assertEqual([e['event'] for e in ControlStore(directory).events(key,cursor)['events']],['agent.initialized']*2)

    def test_typed_dag_guards_data_and_join(self):
        source="""async def main(sdk, apps):
    info = await sdk.system.info()
    if info.platform:
        a = await apps.run('x')
    else:
        a = await apps.run('y')
    return await apps.run('z', value=a)
"""
        art=compile_artifact(source)
        nodes=art.typed_ir
        self.assertEqual([n['capability_id'] for n in nodes],['system.info','app.x','app.y','app.z'])
        edges=art.execution_dag['edges']
        self.assertTrue(all(int(e['from'][1:])<int(e['to'][1:]) for e in edges))
        self.assertEqual({e['from'] for e in edges if e['to']=='c4' and e['kind']=='data'},{'c2','c3'})
        branch=nodes[1]['guard'][0]['node']
        self.assertEqual(readiness(nodes[2],edges,{}, {branch:True}),'SKIPPED')
        self.assertEqual(readiness(nodes[3],edges,{'c3':'SKIPPED'},{}),'PENDING')
        self.assertEqual(readiness(nodes[3],edges,{'c2':'SUCCEEDED','c3':'SKIPPED'},{}),'READY')
        cases=[dict(to='end',when='ON_ERROR',**{'from':'a'}),dict(to='end',when='AFTER_TERMINAL',**{'from':'b'})]
        node=dict(node_id='end',guard=[],join='JOIN_ANY')
        self.assertEqual(readiness(node,cases,{'a':'FAILED','b':'RUNNING'},{}),'READY')
        node['join']='JOIN_ALL'
        self.assertEqual(readiness(node,cases,{'a':'FAILED','b':'RUNNING'},{}),'PENDING')
        self.assertEqual(readiness(node,cases,{'a':'FAILED','b':'CANCELLED'},{}),'READY')


class ParentAcceptance(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=initialize(Path(self.temp.name))
        self.prompts=[]
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                facts=json.loads(req['messages'][-1]['content'])
                owner.prompts.append(facts)
                goal=facts['goal']
                # Mock arm coordinates belong only to Table. Run the policy through the SDK DAG.
                calls=[]
                for c in PLATE:
                    if c=='green' and any(m['role']=='assistant' for m in req['messages']):
                        calls.append("    await sdk.robot.arm_pose()")
                    src=owner.kernel.robot.origin[c]
                    calls.extend([f"    p = await sdk.robot.plan_arm_move(position_m={src}, pitch_deg=76.0)",
                                  "    await sdk.robot.execute_arm_plan(plan_id=p['id'])",
                                  "    await sdk.robot.set_gripper(opening=0.0)",
                                  "    state = await sdk.robot.gripper_state()",
                                  "    if state['opening'] == 0.0:",
                                  "        await sdk.robot.set_gripper(opening=1.0)",
                                  "        await sdk.robot.set_gripper(opening=0.0)",
                                  f"    p = await sdk.robot.plan_arm_move(position_m={PLATE[c]}, pitch_deg=76.0)",
                                  "    await sdk.robot.execute_arm_plan(plan_id=p['id'])",
                                  "    await sdk.robot.set_gripper(opening=1.0)",
                                  f"    await sdk.evidence.verify(predicate='{c}')"])
                source='\n'.join(['async def main(sdk, apps):',*calls,'    return await sdk.evidence.verify(predicate="table")'])
                seen=[json.loads(m['content']) for m in req['messages'] if m['role']=='assistant']
                feedback=[json.loads(m['content']) for m in req['messages'] if m['role']=='user' and isinstance(m['content'],str)]
                if req['messages'][0]['content'].startswith('Validate a read-only answer'):
                    decision={'sufficient':True,'readings':[{'id':facts['measurements'][0]['id'],'path':['opening']}]}
                elif goal=='read the gripper':
                    decision=({'action':'COMPLETE','evidence':feedback[-2][0]['operation_ids']} if seen else
                              {'action':'SYSTEM_CALL','calls':[{'id':'read','name':'robot.gripper_state','params':{}}]})
                elif seen and isinstance(feedback[-2],dict) and 'operations' in feedback[-2] and 'snapshot' not in feedback[-2]:
                    refs=[op['id'] for m in feedback if isinstance(m,dict) for op in m.get('operations',[])
                          if op['capability']=='evidence.verify' and op['state']=='succeeded']
                    decision={'action':'COMPLETE','evidence':refs}
                else:
                    decision={'action':'POLICY_REVISE' if seen else 'POLICY_SUBMIT','source':source}
                body=json.dumps({'choices':[{'message':{'content':json.dumps(decision)},
                                             'finish_reason':'stop'}],'usage':{'total_tokens':300}}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        path=self.root/'config/agentic.toml'
        private_write(path,path.read_text().replace('https://api.deepseek.com/v1','http://127.0.0.1:'+str(self.server.server_port)+'/v1').replace('model = ""','model = "fake"'))
        private_write(self.root/'config/secrets.env','AGENTIC_LLM_API_KEY=test')
        with patch('agentic.adapters.robot_mock.MockRobot',Table):
            self.kernel=Kernel(Config(self.root))
        from dataclasses import replace
        async def verify(predicate):
            colors=PLATE if predicate=='table' else [predicate]
            reached=all(math.dist(self.kernel.robot.points[c],PLATE[c])<.002 for c in colors)
            return dict(status='PASS' if reached else 'FAIL', verified=reached,
                        goal=GOAL if predicate=='table' else predicate, target=predicate)
        caps=self.kernel.catalog.capabilities
        caps['evidence.verify']=replace(caps['evidence.verify'],handler=verify)
        self.endpoint=await self.kernel.start()
        self.client=ACBClient(Transport(self.endpoint),'table')

    async def asyncTearDown(self):
        await self.kernel.stop()
        await asyncio.to_thread(self.server.shutdown)
        self.server.server_close()
        self.temp.cleanup()

    async def exercise(self,failures,revisions):
        self.kernel.robot.failures=failures
        row=await self.client.acb_create(GOAL,request_id='one',acceptance_criteria=CRITERIA)
        key=row['acb_id']
        self.assertEqual((await self.client.acb_create(GOAL,request_id='one',acceptance_criteria=CRITERIA))['acb_id'],key)
        async def wait():
            while True:
                current=await self.client.acb_read(key)
                if current['status'] in DORMANT:return current
                await asyncio.sleep(.05)
        current=await asyncio.wait_for(wait(),100)
        bundle=await self.client.request('acb_export',acb_id=key)
        if 'artifact_path' in bundle:
            bundle=json.loads(Path(bundle['artifact_path']).read_text(encoding='utf-8'))
        self.assertEqual(current['status'],'SUCCEEDED',[(e['event'],str(e['payload'])[:180]) for e in bundle['decisions'] if e['event']=='agent.feedback'])
        self.assertEqual(bundle['episodes'],[])
        self.assertEqual(len(await self.client.acb_list()),1)
        commits=[e['payload'] for e in bundle['decisions'] if e['event']=='graph.committed']
        self.assertEqual(len(commits),revisions)
        if revisions>1:self.assertTrue(commits[-1]['completed_reused'])
        self.assertEqual(self.kernel.robot.grasps,{'carrot':1,'spoon':failures+1})
        self.assertIsNone(self.kernel.robot.held)
        for point in self.kernel.robot.points.values():
            self.assertLess(math.dist(point[:2],PLATE_CENTER),PLATE_RADIUS)
            self.assertAlmostEqual(point[2],.0506,delta=.002)
        self.assertFalse(any(o['capability'].startswith('app.') for o in bundle['operations']))
        verified={o['result']['goal'] for o in bundle['operations'] if o['capability']=='evidence.verify'
                  and (o.get('result') or {}).get('verified')}
        self.assertEqual(verified,{*PLATE,GOAL})

    async def test_handoff_reconcile_and_second_policy(self):
        await self.exercise(2,2)

    async def test_local_recovery_keeps_one_child(self):
        await self.exercise(1,1)

    async def test_observation_policy_cannot_send_motion_and_child_cannot_call_model(self):
        from agentic.execution.acb.adapter import KernelAdapter
        adapter=KernelAdapter(self.kernel)
        row=dict(conversation_id='table',original_goal='verify table')
        for inspect,call in [(True,'sdk.robot.move(0.01)'),(False,"sdk.llm.chat([{'role':'user','content':'x'}])")]:
            child=dict(sub_acb_id='policy-test',observation_request_id='observe-test')
            task_id=adapter.submit(row,child,'async def main(sdk, apps):\n    return await '+call,inspect)
            await self.kernel.tasks.jobs[task_id]
            report=adapter.report(task_id)['report']
            self.assertFalse(report['ok'])
            self.assertEqual(report['error']['code'],'acb_contract')
            self.assertFalse(report['operations'])

    async def test_expression_tracing_preserves_short_circuit_and_chained_comparison(self):
        from types import SimpleNamespace
        calls=[]
        class Apps:
            async def run(self,name):
                calls.append(name)
                return len(calls)
        class Log:
            async def request(self,*args,**kw):return {}
        sdk=SimpleNamespace(_channel=SimpleNamespace(_transport=Log()))
        source="""async def main(sdk, apps):
    a = False and await apps.run('excluded')
    if 0 < await apps.run('first') < await apps.run('second'):
        return await apps.run('finish')
    return await apps.run('excluded')
"""
        trace={}
        self.assertEqual(await execute(source,sdk,Apps(),trace),3)
        self.assertEqual(calls,['first','second','finish'])
        self.assertEqual(list(trace['states'].values()),['SKIPPED','SUCCEEDED','SUCCEEDED','SUCCEEDED','SKIPPED'])
        art=compile_artifact(source)
        self.assertEqual(readiness(art.typed_ir[-1],art.execution_dag['edges'],trace['states'],trace['guards']),'SKIPPED')

    async def test_first_grasp_succeeds(self):
        await self.exercise(0,1)

    async def test_conversation_service_uses_same_parent_as_python_client(self):
        from agentic.execution.service import Service
        self.kernel.robot.failures=0
        private_write(self.root/'var/run/kernel.json',json.dumps(self.endpoint))
        events=[]
        service=Service(self.kernel.config,events.append)
        await service.dispatch('set_mode',{'mode':'task'},1)
        turn=await service.dispatch('begin_turn',{},2)
        report=await asyncio.wait_for(service.dispatch('parent_task',dict(request='read the gripper',turn_id=turn['turn_id']),3),100)
        parent=await ACBClient(Transport(self.endpoint),'default').acb_read(report['acb_id'])
        self.assertEqual(parent['request_id'],turn['turn_id'])
        self.assertEqual(parent['status'],'SUCCEEDED')
        self.assertTrue(report['ok'])
        self.assertTrue(any(event['event']=='operation' for event in events))
