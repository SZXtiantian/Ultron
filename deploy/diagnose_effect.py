"""Replay a recorded decision prefix on a fresh LADDER episode, with live inference.

Only the planner decisions are frozen. Parameters referring to a camera frame
are rebound to this episode. Every requested inference, tool and DAG node runs
through the unmodified Kernel. This driver never resumes an existing task.
"""
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from uuid import uuid4

from agentic.config import Config
from agentic.kernel.runtime import Kernel


async def replay(runtime, trace_path, limit):
    trace = json.loads(trace_path.read_text())
    decisions = [o for o in trace['operations'] if o['capability'] == 'llm.chat'
                 and str(o['owner'].get('call_id')).startswith('turn-')]
    archived = next(e['payload']['source'] for e in trace['events'] if e['event'] == 'graph.committed')
    kernel = Kernel(Config(runtime))
    store = kernel.acbs.store
    agent = kernel.acbs.agent
    budget = dict(trace['acb']['budget'], model_calls=limit)
    row = store.create(uuid4().hex, uuid4().hex, trace['acb']['original_goal'], [], budget)
    key = row['acb_id']
    lease = store.acquire(key, 'fresh-episode-diagnostic', 1500)
    original_infer = agent.infer

    async def infer(current, messages, owner):
        live = await original_infer(current, messages, owner)
        if not str(owner.get('call_id')).startswith('turn-'):
            return live
        saved = decisions[current['agent_turn'] - 1]['result']['content']
        photos = [o for o in agent.history(key) if isinstance(o.get('result'), dict)
                  and o['result'].get('image_available')]
        original_photos = [o for o in trace['operations'] if isinstance(o.get('result'), dict)
                           and o['result'].get('image_available')]
        for old, new in zip(original_photos, photos):
            saved = saved.replace(old['result']['artifact_id'], new['result']['artifact_id'])
        return {**live, 'content': saved}

    agent.infer = infer
    await kernel.start()
    try:
        for _ in decisions:
            await agent.turn(key, lease)
            if store.read(key)['graph_revision']:
                break
        row = store.read(key)
        if row.get('policy') != archived:
            raise RuntimeError('Frozen policy did not commit byte for byte')
        return dict(acb_id=key, state='diagnostic_graph_finished', executed=True, ok=None,
                    graph_errors=row['execution_state']['errors'], budget=row['budget'],
                    spent=row['spent'], policy_sha256=hashlib.sha256(archived.encode()).hexdigest())
    finally:
        await kernel.stop()


if __name__ == '__main__':
    print(json.dumps(asyncio.run(replay(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])))))
