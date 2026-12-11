import time
import unittest

from agentic.execution.acb.contracts import arguments
from agentic.execution.acb.ledger import charge
from agentic.execution.acb.planning import parse_decision
from agentic.execution.native_ir import compile_graph
from agentic.kernel.taskgraph import TaskGraph
from agentic.sdk.errors import AgenticError


CATALOG = [{'name': name} for name in
           ('robot.move_tip','robot.snapshot','robot.arm_pose','evidence.verify','system.info')]


class EisaRuntime(unittest.IsolatedAsyncioTestCase):
    def test_nullable_limits_and_complete_protocol(self):
        request=arguments('acb_create',{'goal':'observe','budget':{'model_calls':None,'recoveries':0}})
        row=dict(budget=request['budget'],spent=dict(model_calls=0,recoveries=0),deadline=time.time()+10)
        charge(row,model_calls=100)
        with self.assertRaises(AgenticError):
            charge(row,model_calls=3,recoveries=1)
        self.assertEqual(row['spent']['model_calls'],100)
        self.assertEqual(parse_decision('```json\n{"action":"WAIT"}\n```')['action'],'WAIT')
        for broken in ('{"action":"WAIT"','{"action":"WAIT","action":"COMPLETE"}'):
            with self.assertRaises(ValueError):
                parse_decision(broken)

    async def test_negative_receipt_safe_branch_and_join(self):
        source="""async def main(sdk, apps):
    move = await sdk.robot.move_tip(position_m=[0.3,0,0.1])
    if move['target_reached']:
        value = await sdk.robot.snapshot()
    else:
        value = await sdk.robot.arm_pose()
    return value
"""
        graph=TaskGraph(compile_graph(source,CATALOG))
        calls=[]
        async def invoke(key,node,params):
            calls.append(node['capability_id'])
            return {'target_reached':False} if len(calls)==1 else {'position_m':[0.27,0,0.1]}
        self.assertEqual(await graph.run(invoke,lambda graph:None),{'position_m':[0.27,0,0.1]})
        self.assertEqual(calls,['robot.move_tip','robot.arm_pose'])
        self.assertIn('SKIPPED',graph.states.values())

    async def test_insufficient_evidence_takes_generated_branch(self):
        source="""async def main(sdk, apps):
    check = await sdk.evidence.verify(artifact_id='frame')
    if check['status']=='PASS':
        return await sdk.robot.move_tip(position_m=[0,0,0.1])
    if check['status']=='UNKNOWN':
        return await sdk.robot.snapshot()
    return await sdk.robot.arm_pose()
"""
        for status,safe in [('UNKNOWN','robot.snapshot'),('FAIL','robot.arm_pose')]:
            graph=TaskGraph(compile_graph(source,CATALOG))
            calls=[]
            async def invoke(key,node,params):
                calls.append(node['capability_id'])
                return {'status':status}
            await graph.run(invoke,lambda graph:None)
            self.assertEqual(calls,['evidence.verify',safe])

    async def test_revision_retains_prepared_device_data(self):
        source="""async def main(sdk, apps):
    p = await sdk.robot.arm_pose()
    return await sdk.robot.move_tip(position_m=p['position_m'])
"""
        compiled=compile_graph(source,CATALOG)
        graph=TaskGraph(compiled)
        pose,move=[k for k,n in graph.nodes.items() if n['kind']=='call']
        graph.operations[pose]='physical-read'
        graph.finish(pose,'SUCCEEDED',{'position_m':[.2,.1,.15]})
        for k in graph.topology:
            n=graph.nodes[k]
            if graph.states[k]=='READY' and n['kind']=='const':
                graph.finish(k,'SUCCEEDED',n['value'])
            elif graph.states[k]=='READY' and n['kind']=='get':
                obj,index=graph.ready_inputs[k]
                graph.finish(k,'SUCCEEDED',obj[index])
        self.assertEqual(graph.states[move],'READY')
        ready=graph.ready_inputs[move]
        revised,retained=graph.revise(compiled,1,graph.state_revision,preserve={move:move})
        self.assertIn(move,retained)
        self.assertEqual(revised.operations[pose],'physical-read')
        self.assertEqual(revised.ready_inputs[move],ready)
        with self.assertRaises(AgenticError):
            graph.revise(compiled,1,graph.state_revision,invalid=[pose],preserve={move:move})

    async def test_late_guard_does_not_release_an_earlier_physical_node(self):
        source="""async def main(sdk, apps):
    move=await sdk.robot.move_tip(position_m=[0.25,0,0.1])
    await sdk.robot.move_tip(position_m=[0.26,0,0.1])
    if not move['target_reached']:
        return await sdk.robot.arm_pose()
    return move
"""
        caps=[dict(c,effect='motion') if c['name']=='robot.move_tip' else c for c in CATALOG]
        graph=TaskGraph(compile_graph(source,caps))
        calls=[]
        async def dispatch(key,node,params):
            calls.append(node['capability_id'])
            return {'target_reached':False}
        await graph.run(dispatch,lambda graph:None)
        self.assertEqual(calls,['robot.move_tip'])
        self.assertEqual(next(iter(graph.errors.values()))['code'],'effect_precondition')

    def test_static_geometry_only_check_requires_measured_motion(self):
        source="""async def main(sdk, apps):
    await sdk.robot.set_gripper(opening=0)
    snap=await sdk.robot.snapshot()
    return await sdk.evidence.verify(effect='payload_held',target='item',artifact_id=snap['artifact_id'],methods=['geometry'])
"""
        caps=[*CATALOG,{'name':'robot.set_gripper','physical_contract':{'role':'aperture'}}]
        with self.assertRaisesRegex(AgenticError,'inspection motion'):
            compile_graph(source,caps)

    def test_missed_loaded_transfer_invalidates_retention_and_uses_measured_probe_origin(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from agentic.execution.acb.store import ControlStore
        from agentic.kernel.effects import EffectState
        with tempfile.TemporaryDirectory() as root:
            store=ControlStore(Path(root))
            guard=EffectState(store,lambda device:device)
            pose=SimpleNamespace(metadata={'physical_contract':dict(device='arm',role='cartesian',inspection_axis=2)})
            op=SimpleNamespace(task_id='owner',id='missed-transfer')
            with store.transaction() as db:
                guard.save(db,'arm',dict(owner='owner',grip_operation='closed',verified=True,probe_issued=True))
            guard.after(op,pose,dict(position_m=[.45,.18,.2]),dict(position_m=[.4,.15,.17],target_reached=False))
            with store.connection() as db:
                state=guard.state(db,'arm')
            self.assertFalse(state['verified'])
            self.assertEqual(state['retention_invalidated_by'],op.id)
            with self.assertRaisesRegex(AgenticError,'unverified'):
                guard.before(op,pose,dict(position_m=[.45,.18,.21]))
            guard.before(op,pose,dict(position_m=[.4,.15,.18]))
