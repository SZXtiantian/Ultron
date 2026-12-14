"""Native ACB integration over the real TCP gateway, provider process and admission."""
import asyncio
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agentic.config import Config, initialize, private_write
from agentic.execution.acb.client import ACBClient
from agentic.execution.native_ir import compile_graph
from agentic.kernel.runtime import Kernel
from agentic.kernel.taskgraph import TaskGraph
from agentic.protocol.transport import Transport
from agentic.sdk.errors import AgenticError


async def until(check,seconds=12):
    async def poll():
        while not check():
            await asyncio.sleep(.01)
    await asyncio.wait_for(poll(),seconds)


class PlanningContext(unittest.TestCase):
    def test_compaction_preserves_owned_state_without_spending_budget(self):
        from agentic.execution.acb.context import prepare, project
        row = dict(original_goal="inspect", current_goal="inspect", goal_constraints=[],
                   acceptance_criteria=[], graph_revision=3, evidence_refs=["e1"],
                   spent={"tokens": 80000}, budget={"tokens": 100000},
                   execution_state={"states":{"n1":"SUCCEEDED","n2":"READY"},
                                    "ready_inputs":{"n2":[12]}})
        history = [{"role":"system","content":"plan"}, {"role":"user","content":"x"*70000}]
        messages, sizes = prepare(history, {}, row, [], {"context_tokens":32768,"output_tokens":2048})
        self.assertLess(sizes["after"]["reservation_input"]+2048, 20000)
        facts = json.loads(messages[-1]["content"])["execution"]
        self.assertEqual(facts["nodes"]["READY"], ["n2"])
        self.assertEqual(facts["evidence_refs"], ["e1"])
        self.assertEqual(row["spent"]["tokens"], 80000)
        self.assertEqual(len(history[1]["content"]), 70000)
        schema = {"operation_plan":"trajectory", "candidates":["string"]}
        self.assertEqual(project(schema), schema)

    def test_short_messages_compact_at_the_sdk_limit_with_terminal_references(self):
        from agentic.execution.acb.context import prepare
        from agentic.sdk.contracts import CONTRACTS
        contract=CONTRACTS['llm.chat']
        limit=contract.input_schema['properties']['messages']['maxItems']
        row=dict(original_goal='inspect',current_goal='inspect',goal_constraints=[],
                 acceptance_criteria=[],graph_revision=1,budget={'tokens':1000000},spent={'tokens':0})
        history=[{'role':'system','content':'inspect'}]+[{'role':'user','content':'ok'}]*(limit-1)
        evidence=[dict(id='frame',capability='evidence.terminal_frame',state='succeeded',
                       result=dict(status='PASS',artifact_id='photo',image_available=True,view='final',
                                   source_operation_id='motion',step=168))]
        messages,compaction=prepare(history[:-1],{},row,evidence,{})
        self.assertIsNone(compaction)
        self.assertEqual(len(messages),limit)
        messages,compaction=prepare(history,{},row,evidence,{})
        contract.inputs({'messages':messages})
        self.assertEqual(compaction['before']['message_count'],limit+1)
        frame=json.loads(messages[-1]['content'])['execution']['device']['terminal_final']
        self.assertEqual((frame['operation'],frame['artifact_id'],frame['source_operation_id']),('frame','photo','motion'))
        self.assertEqual(len(history),limit)


class NativeKernel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=initialize(Path(self.temp.name))
        self.requests=[]
        fixture=self
        class Provider(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                messages=data['messages']
                fixture.requests.append(messages)
                decision=fixture.respond(messages)
                reply=json.dumps({'choices':[{'message':{'content':json.dumps(decision)},'finish_reason':'stop'}],
                                  'usage':{'total_tokens':64}}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(reply)
        self.http=ThreadingHTTPServer(('127.0.0.1',0),Provider)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
        config=self.root/'config/agentic.toml'
        private_write(config,config.read_text().replace('https://api.deepseek.com/v1',
                      'http://127.0.0.1:'+str(self.http.server_port)+'/v1').replace('model = ""','model = "fixture"'))
        private_write(self.root/'config/secrets.env','AGENTIC_LLM_API_KEY=fixture')
        self.kernel=Kernel(Config(self.root))
        self.endpoint=await self.kernel.start()
        self.client=ACBClient(Transport(self.endpoint),'native')

    async def asyncTearDown(self):
        await self.kernel.stop()
        await asyncio.to_thread(self.http.shutdown)
        self.http.server_close()
        self.temp.cleanup()

    def respond(self,messages):
        state=json.loads(messages[-1]['content'])
        if messages[0]['content'].startswith('Validate a read-only answer'):
            return {'sufficient':True,'readings':[{'id':state['measurements'][0]['id'],'path':[]}]}

        if state['goal']=='extension':
            turn=sum(m['role']=='assistant' for m in messages)
            if turn==0:return {'action':'SYSTEM_CALL','calls':[{'id':'find','name':'capability.search','params':{'query':'echo'}},{'id':'list','name':'skill.search','params':{'query':'echo'}}]}
            if turn==1:return {'action':'SYSTEM_CALL','calls':[{'id':'manual','name':'skill.load','params':{'id':'test_echo'}}]}
            if turn==2:return {'action':'POLICY_SUBMIT','source':"async def main(sdk, apps):\n    return await apps.run('test_echo')"}
            observed=next(o for o in self.kernel.scheduler.operations.values() if o.capability=='system.info')
            return {'action':'COMPLETE','evidence':[observed.id],'answer':'observed host'}
        if state['goal']=='once':
            return {'action':'ASK_USER','reason':'test stop'}
        if len(messages)==2:
            name='robot.snapshot' if state['goal']=='photo' else 'robot.gripper_state'
            return {'action':'SYSTEM_CALL','calls':[{'id':'read','name':name,'params':{}}]}
        evidence=messages[-2]['content']
        if isinstance(evidence,list):
            evidence=evidence[0]['text']
        return {'action':'COMPLETE','answer':'reading','evidence':json.loads(evidence)[0]['operation_ids']}

    async def test_first_inference_queues_cancel_and_release(self):
        sched=self.kernel.scheduler
        async with sched.resources.acquire(['llm'],owner='occupied'):
            first=await self.client.acb_create('once')
            second=await self.client.acb_create('once')
            await until(lambda:len(sched.resources.waiters)==2)
            ops=list(sched.operations.values())
            self.assertEqual({o.owner['acb_id'] for o in ops},{first['acb_id'],second['acb_id']})
            self.assertTrue(all(o.queue=='model' and o.state=='queued' for o in ops))
            self.assertEqual(self.requests,[])
            await self.client.acb_cancel(first['acb_id'])
        await until(lambda:self.kernel.acbs.store.read(second['acb_id'])['status']=='WAITING_HUMAN')
        self.assertEqual(len(self.requests),1)
        await until(lambda:self.kernel.acbs.store.read(first['acb_id'])['status']=='CANCELLED')
        self.assertEqual(self.kernel.acbs.store.children(second['acb_id']),[])

    async def test_acb_planner_and_sdk_share_without_extra_model_calls(self):
        def reply(messages):
            if messages[0]['content']=='private-sdk-role':
                return {'answer':'move the green item second'}
            if len(self.requests)==1:
                return {'action':'SYSTEM_CALL','calls':[dict(id='delegate',name='llm.chat',
                    params={'messages':[{'role':'system','content':'private-sdk-role'},
                                        {'role':'user','content':'Which item is second?'}]})]}
            return {'action':'ASK_USER','reason':'test finished'}
        self.respond=reply
        key=(await self.client.acb_create('order the items'))['acb_id']
        await until(lambda:self.kernel.acbs.store.read(key)['status']=='WAITING_HUMAN')
        self.assertEqual(len(self.requests),3)
        _,sdk,planner=self.requests
        self.assertEqual(sdk[0],{'role':'system','content':'private-sdk-role'})
        self.assertEqual(sdk[-1]['content'],'Which item is second?')
        received=json.loads(sdk[1]['content'])['acb_context']
        self.assertEqual(received['goal'],'order the items')
        self.assertTrue(any(v['role']=='planner' and 'llm.chat' in v['decision'] for v in received['history']))
        history=json.loads(planner[1]['content'])['acb_context']['history']
        peer=next(v for v in history if v['role']=='assistant')
        self.assertIn('green item second',peer['reply'])
        self.assertEqual(peer['question'],'Which item is second?')
        self.assertNotIn('private-sdk-role',json.dumps(history))
        row=self.kernel.acbs.store.read(key)
        self.assertEqual(row['spent']['model_calls'],3)
        self.assertNotIn('"acb_context"',json.dumps(row['agent_context']))
        for req in (sdk,planner):
            self.assertEqual(sum('"acb_context"' in str(m['content']) for m in req),1)

    async def test_model_selects_telemetry(self):
        row=await self.client.acb_create('读取当前夹爪开度。')
        report=await asyncio.wait_for(self.client.follow(row['acb_id']),12)
        self.assertTrue(report['ok'],report)
        ops=self.kernel.acbs.agent.history(row['acb_id'])
        self.assertEqual([o['capability'] for o in ops],['llm.chat','robot.gripper_state','llm.chat','llm.chat'])
        self.assertTrue(all(o['owner']['origin']=='agent' for o in ops))

    async def test_verified_completion_after_resume_clears_prior_stop_reason(self):
        normal=self.respond
        self.respond=lambda messages: {'action':'ASK_USER','reason':'paused at an earlier decision'}
        row=await self.client.acb_create('read the gripper opening')
        key=row['acb_id']
        await until(lambda: self.kernel.acbs.store.read(key)['status']=='WAITING_HUMAN')
        def continue_read(messages):
            if not any(o['capability']=='robot.gripper_state' for o in self.kernel.acbs.agent.history(key)):
                return {'action':'SYSTEM_CALL','calls':[{'id':'read','name':'robot.gripper_state','params':{}}]}
            return normal(messages)
        self.respond=continue_read
        await self.client.acb_resume(key)
        await until(lambda: self.kernel.acbs.store.read(key)['status']=='SUCCEEDED')
        self.assertIsNone(self.kernel.acbs.store.read(key)['error'])

    async def test_alternate_decision_tag_uses_one_turn_and_preserves_validation(self):
        from agentic.execution.acb.planning import decision_action
        self.respond = lambda messages: {'type': 'ASK_USER', 'reason': 'No measurement requested'}
        row = await self.client.acb_create('alternate decision tag')
        await until(lambda: self.kernel.acbs.store.read(row['acb_id'])['status'] == 'WAITING_HUMAN')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(decision_action({'action':'POLICY_SUBMIT','type':'json_object'}),'POLICY_SUBMIT')
        with self.assertRaisesRegex(AgenticError, 'Conflicting'):
            decision_action({'action': 'WAIT', 'type': 'SYSTEM_CALL'})

    async def test_target_binding_advertises_and_enforces_the_same_nested_schema(self):
        capability = self.kernel.catalog.get('evidence.bind_targets')
        public_schema = capability.describe()['input_schema']
        boot_args = self.kernel.discovery.abi[capability.name]['arguments']
        self.assertEqual(boot_args['targets'], public_schema['properties']['targets'])
        target = {'name': 'observed instance', 'pixel': [2, 2]}
        arguments = {'artifact_id': 'frame', 'targets': [target]}
        with self.assertRaisesRegex(AgenticError, 'bounds'):
            capability.validate(arguments)
        target['bounds'] = [0, 0, 4, 4]
        self.assertEqual(capability.validate(arguments), arguments)

    async def test_two_successful_observation_graphs_do_not_spend_recovery_budget(self):
        def respond(messages):
            state = json.loads(messages[-1]['content'])
            methods = ['robot.gripper_state', 'system.info']
            revision = state['graph_revision']
            if revision == len(methods):
                return {'action':'ASK_USER', 'reason':'observations complete'}
            return {'action':'POLICY_SUBMIT', 'source':'async def main(sdk, apps):\n    return await sdk.'
                    + methods[revision] + '()'}
        self.respond = respond
        row = await self.client.acb_create('two independent observations',budget={'recoveries':0})
        key = row['acb_id']
        await until(lambda: self.kernel.acbs.store.read(key)['status']=='WAITING_HUMAN')
        stored = self.kernel.acbs.store.read(key)
        self.assertEqual(stored['graph_revision'], 2)
        self.assertEqual(stored['spent'].get('recoveries',0), 0)

    async def test_kernel_executes_nested_dict_get_from_a_policy(self):
        source = """async def main(sdk, apps):
    results = {"first": {"valid": True}}
    if results["first"].get("valid", False):
        return results["first"].get("missing", 42)
    return 0
"""
        graph = TaskGraph(compile_graph(source, self.kernel.catalog.describe()))
        async def unexpected_dispatch(*args):
            self.fail('A local dictionary lookup submitted an Operation')
        self.assertEqual(await graph.run(unexpected_dispatch, lambda g: None), 42)

    async def test_retention_pairs_only_owned_grip_motion_and_same_camera(self):
        from dataclasses import replace
        from unittest.mock import patch
        registry = self.kernel.catalog.capabilities
        movement = replace(registry['robot.move'], metadata={
            'physical_contract': {'role':'cartesian', 'device':'arm'}})
        def record(ident, cap, time, **result):
            return dict(id=ident, capability=cap, state='succeeded', started_at=time,
                        finished_at=time+0.5, result=result)
        before = record('before','robot.snapshot',1,frame_id='main',image_available=True)
        other = record('other','robot.snapshot',2,frame_id='other',image_available=True)
        grip = record('grip','robot.set_gripper',3)
        move = record('lift','robot.move',4,target_reached=True,position_m=[0,0,0.2])
        after = record('after','robot.snapshot',5,frame_id='main',image_available=True)
        history = [before, other, grip, move, after]
        match = self.kernel.discovery.retention_reference
        with patch.dict(registry, {'robot.move':movement}):
            with patch.object(self.kernel.effects,'grip_operation',return_value='grip'):
                self.assertEqual(match('task',history,after),(before,grip,move))
                self.assertIsNone(match('task',[other,grip,move,after],after))
                self.assertIsNone(match('task',[before,grip,after],after))
            self.assertIsNone(match('different task',history,after))

    async def test_install_discover_load_compile_and_execute(self):
        app=self.root/'apps/test_echo'
        skill=self.root/'skills/app/test_echo'
        app.mkdir()
        skill.mkdir()
        (app/'app.toml').write_text('id="test_echo"\ndescription="Read a host observation"\nparameters=[]\n')
        (app/'main.py').write_text('async def run(sdk):\n    return await sdk.system.info()\n')
        (skill/'SKILL.md').write_text('Use test_echo to read system information.')
        row=await self.client.acb_create('extension',budget={'model_calls':5})
        report=await asyncio.wait_for(self.client.follow(row['acb_id']),15)
        self.assertTrue(report['ok'],report)
        ops=self.kernel.acbs.agent.history(row['acb_id'])
        app_op=next(o for o in ops if o['capability']=='app.test_echo')
        nested=next(o for o in ops if o['capability']=='system.info')
        self.assertIn(app_op['id'],nested['owner']['causal_operation_ids'])
        self.assertEqual(nested['app_call'],'test_echo')
        self.assertEqual(self.kernel.acbs.store.read(row['acb_id'])['graph_revision'],1)

    async def test_native_join_waits_and_skips_inactive_branch(self):
        source="""async def main(sdk, apps):
    a = await sdk.submit(sdk.system.sleep(0.05))
    b = await sdk.submit(sdk.system.info())
    result = await sdk.wait(b)
    done = await sdk.wait(a)
    if result:
        return await sdk.robot.gripper_state()
    return await sdk.robot.arm_pose()
"""
        graph=TaskGraph(compile_graph(source,self.kernel.catalog.describe()))
        sched=self.kernel.scheduler
        admissions=[]
        async def call(key,n,params):
            admissions.append((n['capability_id'],len([o for o in sched.operations.values() if o.state=='succeeded'])))
            op=sched.submit('fixture',n['capability_id'],params,source_node=key)
            await sched.events[op].wait()
            record=sched.get('fixture',op)
            self.assertEqual(record['state'],'succeeded',record)
            return record['result']
        await graph.run(call,lambda g:None)
        self.assertEqual(dict(admissions)['robot.gripper_state'],2)
        self.assertNotIn('robot.arm_pose',dict(admissions))
        self.assertIn('SKIPPED',graph.states.values())

    async def test_revision_preserves_inputs_and_rejects_stale_base(self):
        caps=self.kernel.catalog.describe()
        ir=compile_graph("async def main(sdk, apps):\n    a=await sdk.system.info()\n    return a\n",caps)
        graph=TaskGraph(ir)
        first=next(iter(graph.ready))
        graph.finish(first,'SUCCEEDED',{'sample':1})
        ready=graph.snapshot()['ready_inputs']
        revised,reused=graph.revise(ir,1,graph.state_revision)
        self.assertEqual(revised.snapshot()['ready_inputs'],ready)
        self.assertEqual(set(reused),set(ir['nodes']))
        with self.assertRaises(AgenticError):
            graph.revise(ir,1,0)
        graph.states[first]='RUNNING'
        restored=TaskGraph(ir)
        restored.restore(graph.snapshot())
        self.assertEqual(restored.states[first],'UNKNOWN')
        self.assertNotIn(first,restored.ready)


    async def test_revision_fences_inflight_failure_and_keeps_ready_data(self):
        def node(key,deps=(),kind='identity',**kw):
            return dict(node_id=key,kind=kind,inputs=list(deps),guard=[],dependencies=list(deps),**kw)
        nodes={'sample':node('sample',kind='const',value='observation'),
               'ready':node('ready',['sample']),'running':node('running',['sample']),
               'failed':node('failed',['sample']),'blocked':node('blocked',['failed'])}
        ir=dict(nodes=nodes,returns=[])
        graph=TaskGraph(ir)
        graph.finish('sample','SUCCEEDED','observation')
        graph.ready.remove('running')
        graph.states['running']='RUNNING'
        graph.finish('failed','FAILED')
        self.assertEqual(graph.states['blocked'],'BLOCKED')
        revised,reused=graph.revise(ir,1,graph.state_revision)
        self.assertEqual(set(reused),{'sample','ready','running'})
        self.assertEqual(revised.states['running'],'RUNNING')
        self.assertEqual(revised.ready_inputs['ready'],['observation'])
        with self.assertRaises(AgenticError):
            graph.revise(dict(ir,nodes={k:v for k,v in nodes.items() if k!='running'}),1,graph.state_revision)
        graph.finish('running','UNKNOWN')
        with self.assertRaisesRegex(AgenticError,'uncertain'):
            graph.revise(ir,1,graph.state_revision)

    async def test_finished_operation_recovered_from_journal_after_lost_checkpoint(self):
        caps=self.kernel.catalog.describe()
        ir=compile_graph('async def main(sdk, apps):\n    return await sdk.robot.move(0.01)',caps)
        g=TaskGraph(ir)
        first=next(iter(g.ready))
        g.finish(first,'SUCCEEDED',0.01)
        motion=next(k for k,n in g.nodes.items() if n.get('capability_id')=='robot.move')
        g.states[motion]='RUNNING'
        record=dict(id='one',owner={'node_id':motion,'graph_revision':1},kind='command',started_at=1,
                    capability='robot.move',state='succeeded',result={'measured':True})
        restored=TaskGraph(ir)
        restored.restore(g.snapshot(),[record])
        self.assertEqual(restored.states[motion],'SUCCEEDED')
        self.assertEqual(restored.cache[motion],{'measured':True})
        self.assertNotIn(motion,restored.ready)
        uncertain=TaskGraph(ir)
        uncertain.restore(g.snapshot(),[dict(record,state='running',result=None)])
        self.assertEqual(uncertain.states[motion],'UNKNOWN')

    async def test_empty_or_unknown_grip_prevents_transport(self):
        from types import SimpleNamespace
        effects=self.kernel.effects
        gripper=SimpleNamespace(metadata={'physical_contract':{'device':'fixture','role':'aperture'}})
        arm=SimpleNamespace(metadata={'physical_contract':{'device':'fixture','role':'cartesian','inspection_axis':2}})
        op=SimpleNamespace(task_id='a',id='command')
        initial=[.2,0,.1]
        effects.after(op,arm,{'position_m':initial},{'position_m':initial})
        effects.before(op,gripper,{'opening':0})
        effects.after(op,gripper,{'opening':0},{'opening':0,'target_reached':True})
        with self.assertRaisesRegex(AgenticError,'precondition_unknown'):
            effects.before(op,arm,{'position_m':[.3,0,.1]})
        effects.before(op,arm,{'position_m':[.2,0,.11]})
        with self.assertRaisesRegex(AgenticError,'precondition_unknown'):
            effects.before(op,arm,{'position_m':[.2,0,.12]})
        with self.assertRaisesRegex(AgenticError,'payload_scope'):
            effects.before(SimpleNamespace(task_id='b',id='other'),gripper,{'opening':1})
        partial=SimpleNamespace(task_id='a',id='partial')
        effects.before(partial,gripper,{'opening':.6})
        receipt=dict(opening=1.,target_reached=False,command_completed=True,stable=True)
        effects.after(partial,gripper,{'opening':.6},receipt)
        self.assertEqual(receipt['release_scope'],'outstanding')
        with self.assertRaises(AgenticError) as denied:
            effects.before(op,arm,{'position_m':[.3,0,.1]})
        self.assertEqual(denied.exception.code,'precondition_unknown')
        self.assertEqual(denied.exception.details['release_attempt']['operation_id'],'partial')
        self.assertFalse(denied.exception.details['command_may_have_been_sent'])
        with self.assertRaisesRegex(AgenticError,'payload_scope'):
            effects.before(SimpleNamespace(task_id='b',id='other'),gripper,{'opening':1})
        full=dict(opening=1,target_reached=True)
        effects.after(op,gripper,{'opening':1},full)
        self.assertEqual(full['release_scope'],'cleared')
        effects.before(op,arm,{'position_m':[.3,0,.1]})

    async def test_compiler_binds_registered_service_sdk_spelling(self):
        source='async def main(sdk, apps):\n    return await sdk.evidence.verify(artifact_id="sample")'
        graph=compile_graph(source,self.kernel.catalog.describe())
        self.assertEqual([n['capability_id'] for n in graph['nodes'].values() if n['kind']=='call'],['evidence.verify'])
        with self.assertRaises(AgenticError):
            compile_graph(source.replace('evidence.verify','unregistered.verify'),self.kernel.catalog.describe())
