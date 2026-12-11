"""Fault injection on a fresh simulated device. The fixture is excluded from benchmark scores."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from uuid import uuid4

from agentic.config import Config
from agentic.execution.acb.planning import message, parse_decision
from agentic.kernel.runtime import Kernel
from agentic.sdk.errors import AgenticError


SOURCE = """async def main(sdk, apps):
    start = await sdk.robot.arm_pose()
    xyz = start['position_m']
    target = [xyz[0], xyz[1], xyz[2] + 0.02]
    receipt = await sdk.robot.move_tip(position_m=target)
    if not receipt['target_reached']:
        return receipt
    check = await sdk.evidence.verify(effect='tip_at',position_m=target)
    if check['status'] != 'PASS':
        return check
    telemetry = await sdk.submit(sdk.system.info())
    pose = await sdk.submit(sdk.robot.arm_pose())
    prepared = await sdk.wait(pose)
    await sdk.wait(telemetry)
    return {'prepared':prepared,'confirmation':await sdk.evidence.verify(effect='tip_at',position_m=target)}
"""


async def run(root):
    kernel=Kernel(Config(root))
    store=kernel.acbs.store
    agent=kernel.acbs.agent
    row=store.create(uuid4().hex,uuid4().hex,'Raise the measured tip 20 mm and confirm its final pose after resuming.',[],{})
    key=row['acb_id']
    lease=store.acquire(key,'incremental-fixture',1200)
    async def unavailable():
        raise AgenticError('fixture_offline','Diagnostic telemetry unavailable. An independent registered read may replace it.')
    original=kernel.catalog.get('system.info')
    kernel.catalog.capabilities[original.name]=replace(original,handler=unavailable)
    await kernel.start()
    try:
        await agent.execute(store.read(key),lease,{'source':SOURCE})
        snapshot=kernel.get_execution_snapshot(key)
        if not snapshot['failed_nodes'] or not snapshot['verified_progress']:
            raise RuntimeError('Fixture did not reach the intended partial completion')
        prepared={k:v for k,v in snapshot['ready_inputs'].items()
                  if any(isinstance(arg,dict) and 'position_m' in arg for arg in v)}
        if not prepared:
            raise RuntimeError('No READY node contains measured pose data')
        row=store.read(key)
        # This controlled experiment requests one revision from the actual registered model.
        request=message(dict(goal=row['original_goal'],source=SOURCE,verified_progress=snapshot['verified_progress'],
                             failed_nodes=snapshot['failed_nodes'],errors=snapshot['errors'],ready_inputs=prepared))
        response=await agent.infer(row,[{'role':'system','content':
            'Revise this diagnostic Python policy. Keep the measured prefix and parallel pose read identical. '
            'Replace only the unavailable system.info call with robot.gripper_state. Return only a JSON object '
            'with action POLICY_REVISE and the complete source. Preserve valid physical progress.'},request],
            agent.owner(row,call='fixture-replan'))
        revision=parse_decision(response['content'])
        if revision['action']!='POLICY_REVISE':
            raise RuntimeError('Model supplied no policy revision')
        import ast
        expected=SOURCE.replace('sdk.system.info()','sdk.robot.gripper_state()')
        if ast.dump(ast.parse(revision['source']))!=ast.dump(ast.parse(expected)):
            raise RuntimeError('Model revision exceeds the controlled one-node fault experiment')
        revision['preserve']={k:k for k in prepared}
        await agent.execute(row,lease,revision)
        after=kernel.get_execution_snapshot(key)
        revised=kernel.graphs[key]
        operations=agent.history(key)
        moves=[o['id'] for o in operations if o['capability']=='robot.move_tip']
        passed=[o['id'] for o in operations if o['capability']=='evidence.verify'
                and o['state']=='succeeded' and o['result'].get('status')=='PASS']
        retained={k:revised.retained_from.get(k) for k in prepared}
        ok=(len(moves)==1 and len(passed)==2 and not after['failed_nodes']
            and after['graph_revision']==2 and all(k==v for k,v in retained.items()))
        return dict(acb_id=key,state='controlled_revision_evaluated',ok=ok,executed=True,
                    graph_revisions=[snapshot['graph_revision'],after['graph_revision']],motion_operations=moves,
                    verification_operations=passed,retained_ready_inputs=prepared,retained_from=retained)
    finally:
        await kernel.stop()


if __name__=='__main__':
    print(json.dumps(asyncio.run(run(Path(sys.argv[1])))))
