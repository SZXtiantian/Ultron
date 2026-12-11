"""Collect labelled-test candidate frames on a *fresh simulated* episode only.

Reconstruct the observed prefix of a supplied successful inspection, then reduce
the grip gradually while recording the same view. Labels are assigned offline
from the images, independently of the verifier and official scorer.
"""
import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4

from agentic.config import Config
from agentic.kernel.runtime import Kernel


async def collect(root, trace):
    config=Config(root)
    if config.robot['backend']!='ladder':
        raise ValueError('This experiment requires the LADDER simulator')
    source=json.loads(trace.read_text())
    ops=sorted(source['operations'],key=lambda o:o['created_at'])
    goal=source['acb']['original_goal']
    kernel=Kernel(config)
    row=kernel.acbs.store.create(uuid4().hex,uuid4().hex,goal,[],{})
    key=row['acb_id']
    kernel.acbs.store.acquire(key,'inspection-data-collection',600)
    agent=kernel.acbs.agent
    await kernel.start()
    try:
        row=kernel.acbs.store.read(key)
        sequence=0
        async def call(name,params):
            nonlocal sequence
            sequence+=1
            return await agent.call(row,agent.owner(row,call='sample-'+str(sequence)),name,params)
        before=await call('robot.snapshot',{})
        bind=next(o for o in ops if o['capability']=='evidence.bind_targets')
        await call('evidence.bind_targets',dict(artifact_id=before['artifact_id'],
                   targets=bind['params']['targets'],method='geometry'))
        closed=False
        for op in ops:
            if op['capability'] not in ('robot.move_tip','robot.set_gripper'):continue
            await call(op['capability'],op['params'])
            if op['capability']=='robot.set_gripper' and op['params']['opening']<1:
                closed=True
                await call('robot.snapshot',{})
            elif closed and op['capability']=='robot.move_tip':
                break
        await call('robot.snapshot',{})
        grip=await call('robot.gripper_state',{})
        opening=grip['opening']
        for fraction in (.25,.50,.75,1.0):
            await call('robot.set_gripper',{'opening':opening+(1-opening)*fraction})
            await call('robot.snapshot',{})
        return dict(acb_id=key,state='data_collected',ok=True,executed=True)
    finally:
        await kernel.stop()


if __name__=='__main__':
    print(json.dumps(asyncio.run(collect(Path(sys.argv[1]),Path(sys.argv[2])))))
