"""One-factor simulation replay. Stop arm movement and keep the existing close target at step 142."""
import asyncio
import hashlib
import os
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
        key=store.create(uuid4().hex,uuid4().hex,"Controlled L1 stationary retention after inspection",[],{})["acb_id"]
        store.acquire(key,"controlled-replay",900)
        row=store.read(key)
        seq=0
        async def call(cap,params):
            nonlocal seq
            seq+=1
            return await agent.call(row,agent.owner(row,call=f"replay-{seq}"),cap,params)

        before_art={}
        photos=case/"runtime/var/data/photos"
        expected=original/"runtime/var/data/photos"
        recorded={json.loads(p.read_bytes())["step"]:p.parent for p in expected.glob("*/metadata.json")}
        log=[]
        async def snap(expected_step, compare=True):
            receipt=await call("robot.snapshot",{})
            folder=photos/receipt["artifact_id"]
            meta=json.loads((folder/"metadata.json").read_bytes())
            assert not compare or meta["step"]==expected_step,(meta["step"],expected_step)
            sha=lambda f:hashlib.sha256(f.read_bytes()).hexdigest()
            exact=sha(folder/"frame.jpg")==sha(recorded[expected_step]/"frame.jpg") if compare else None
            log.append(dict(step=meta["step"],artifact_id=folder.name,matched_original_rgb=exact))
            print("frame",log[-1],flush=True)
            if compare and not exact:
                raise RuntimeError("Replayed scene diverged before intervention")
            return folder.name
        inputs=json.loads(next((original/"runs/evaluations").glob("*/trace.json")).read_bytes())["operations"]
        motions=[op for op in inputs if op["capability"] in ("robot.set_gripper","robot.move_tip")]
        episode=Path((original/"runs/current").read_text().strip())
        device=[entry for entry in map(json.loads,(episode/"device.jsonl").read_bytes().splitlines())
                if entry["op"] in ("set_gripper","move_tip") and entry["after"]<=142]
        frame=await snap(0)
        for cmd,op in zip(device,motions):
            assert op["capability"]=="robot."+cmd["op"]
            if cmd["before"] in (0,95):
                item="carrot" if cmd["before"]==0 else "spoon"
                ref=next(x for x in inputs if x["capability"]=="perception.locate"
                         and x["owner"]["graph_revision"]==(1 if item=="carrot" else 5)
                         and x["params"].get("target",{}).get("name")==item)
                obj=await call("perception.locate",dict(before=frame,target=ref["params"]["target"]))
                assert obj["status"]=="PASS",obj
                before_art[item]=(frame,obj["instance_id"])
            params=dict(op["params"])
            if cmd["before"]>=95 and os.environ["TRIAL_MODE"]=="fast" and op["capability"]=="robot.move_tip":
                params["speed_scale"]=1.
            receipt=await call(op["capability"],params)
            if cmd["before"]>=95:
                log.append(dict(capability=op["capability"],receipt=receipt))
                print("phase",receipt,flush=True)
                if op["capability"]=="robot.move_tip" and not receipt["target_reached"]:
                    raise RuntimeError("Common endpoint tolerance missed")
            end=cmd["after"]
            if end in (45,95,142):
                frame=await snap(end,compare=end<=95)
            if end in (45,142):
                item="carrot" if end==45 else "spoon"
                original_frame,instance=before_art[item]
                result=await call("evidence.verify",dict(effect="payload_held",target=item,methods=["sensor","geometry"],
                    before_artifact_id=original_frame,artifact_id=frame,instance_id=instance))
                print(item,result["status"],result["reason"],flush=True)
                log.append(dict(effect=result["status"],reason=result["reason"]))
                if end==45: assert result["status"]=="PASS"
        result=await call("robot.set_gripper",dict(opening=0.0,settle_steps=7))
        log.append(dict(intervention=result))
        status=await call("robot.status",{})
        await snap(status["step"],False)
        (case/"control-result.json").write_text(json.dumps(log,indent=2))
    finally:
        await kernel.stop()


if __name__=="__main__":
    asyncio.run(run(*map(Path,sys.argv[1:])))
