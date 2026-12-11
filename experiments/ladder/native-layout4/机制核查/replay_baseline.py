"""One-factor simulation replay. Stop arm movement and keep the existing close target at step 142."""
import asyncio
import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

from agentic.config import Config
from agentic.kernel.runtime import Kernel


async def run(case, original):
    kernel=Kernel(Config(case/"runtime"))
    await kernel.start()
    try:
        agent=kernel.acbs.agent
        store=kernel.acbs.store
        key=store.create(uuid4().hex,uuid4().hex,"Replay archived LADDER GPT-Policy actions for segment step measurement",[],{})["acb_id"]
        store.acquire(key,"controlled-replay",900)
        row=store.read(key)
        seq=0
        async def call(cap,params):
            nonlocal seq
            seq+=1
            return await agent.call(row,agent.owner(row,call=f"replay-{seq}"),cap,params)

        for ref in json.loads((case/"archived-actions.json").read_bytes()):
            if ref["name"]=="set_gripper":
                await call("robot.set_gripper",dict(opening=ref["args"]["gripper"]))
            else:
                poses=ref["args"].get("poses") or [ref["args"]["target"]]
                await call("robot.move_tip",dict(position_m=poses[-1]["pose_xyzquat"][:3]))
    finally:
        await kernel.stop()

if __name__=="__main__":
    asyncio.run(run(*map(Path,sys.argv[1:])))
