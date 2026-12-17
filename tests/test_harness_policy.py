import json
import os
from pathlib import Path
from unittest.mock import patch
from test_harness_gateway import GatewayTests as Fixture, BASE
import unittest
from agentic.execution.harness.policy import scene_input, dry_run, instruction, validate
from agentic.execution.harness.gateway import Gateway
from agentic.execution.harness.runtime import Runtime
from agentic.execution.native_ir import compile_graph
from agentic.config import Config, private_write
from agentic.kernel.runtime import Kernel


@unittest.skipUnless(BASE,'pinned build required')
class Policies(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=Fixture.asyncSetUp

    async def test_dry_run(self):
        base=Path(BASE)
        scene=json.loads((base.parent/'remaining-goals-v40/latest/live-step0.json').read_text())
        task=json.loads(Path('experiments/ladder/ten-goals/B05-step0.json').read_text())['task']
        state=scene_input(scene,task,0)
        self.assertEqual(len(state['remaining']),10)
        store=self.k.acbs.store
        key=store.create('preview','test',task,[],{})['acb_id']
        lease=store.acquire(key,'host',60)
        rt=Runtime(store,key,lease,BASE)
        self.addAsyncCleanup(rt.dispose)
        Gateway(rt,self.k,lambda row:state)
        await rt.start()
        self.response=lambda msgs:json.dumps(json.loads(json.loads(msgs[-1]['content'])['history'][-1]['content'][0]['text'])['schema'])
        proposal=json.loads((await rt.run(instruction(state)))['reply'])
        root=self.k.config.root
        cfg=base.parent/'remaining-goals-v40/gen2/runtime/config/agentic.toml'
        private_write(root/'config/agentic.toml',cfg.read_text())
        k=Kernel(Config(root))
        self.addAsyncCleanup(k.stop)
        with patch.object(k.scheduler,'submit',side_effect=AssertionError), patch.object(k,'submit_graph',side_effect=AssertionError):
            result=dry_run(k,proposal,state,'root')
            self.assertFalse(k.graphs)
            calls=[n for n in result['graph']['nodes'].values() if n['kind']=='call']
            self.assertEqual([c['capability_id'] for c in calls if c['capability_id']!='robot.move_tip'],
                ['grasp.plan','robot.snapshot','robot.set_gripper','robot.snapshot','evidence.verify',
                 'robot.set_gripper','robot.snapshot','evidence.verify'])
            self.assertTrue(all(n['guard'] and n['dependencies'] for n in calls[1:]))
            self.assertEqual(result['runtime_admission'],'not_evaluated')
            baseline=compile_graph(Path('experiments/ladder/ten-goals/policy-all.py').read_text(),k.catalog.describe(),())
            print('nodes',len(result['graph']['nodes']),len(baseline['nodes']))
            (base/'preview.json').write_text(json.dumps(dict(state=state,proposal=proposal,**result)))
        for change in (dict(order=['import os']),dict(base=2),dict(grip='bad'),dict(done=True),
                       dict(segment=proposal['segment'][:-1]),dict(segment=list(reversed(proposal['segment']))),
                       dict(destination='foreign'),dict(order=proposal['order'][:1])):
            with self.assertRaises(ValueError):
                validate(dict(proposal,**change),state,'root')
        with self.assertRaises(ValueError):
            validate(proposal,state,'planner')

del Fixture
