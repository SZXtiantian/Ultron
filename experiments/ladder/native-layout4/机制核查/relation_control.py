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
        key=store.create(uuid4().hex,uuid4().hex,"Controlled L2 relation replay from measured transport",[],{})["acb_id"]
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
            assert meta["step"]==expected_step,(meta["step"],expected_step)
            sha=lambda f:hashlib.sha256(f.read_bytes()).hexdigest()
            exact=sha(folder/"frame.jpg")==sha(recorded[expected_step]/"frame.jpg") if compare else None
            log.append(dict(step=expected_step,artifact_id=folder.name,matched_original_rgb=exact))
            print("frame",log[-1],flush=True)
            if compare and not (exact and sha(folder/"rgbd.npz")==sha(recorded[expected_step]/"rgbd.npz")):
                raise RuntimeError("Replayed scene diverged before intervention")
            return folder.name
        inputs=json.loads(next((original/"runs/evaluations").glob("*/trace.json")).read_bytes())["operations"]
        motions=[op for op in inputs if op["capability"] in ("robot.set_gripper","robot.move_tip")]
        episode=Path((original/"runs/current").read_text().strip())
        device=[entry for entry in map(json.loads,(episode/"device.jsonl").read_bytes().splitlines())
                if entry["op"] in ("set_gripper","move_tip") and entry["after"]<=142]
        frame=await snap(0)
        located={}
        for item in ("carrot","plate"):
            ref=next(x for x in inputs if x["capability"]=="perception.locate" and x["owner"]["graph_revision"]==1 and x["params"].get("target",{}).get("name")==item)
            located[item]=await call("perception.locate",dict(before=frame,target=ref["params"]["target"]))
            assert located[item]["status"]=="PASS",located[item]
        source=located["carrot"]
        first=frame
        for cmd,op in zip(device,motions):
            assert op["capability"]=="robot."+cmd["op"]
            await call(op["capability"],op["params"])
            if cmd["after"]==45:
                inspect_frame=await snap(45)
                held=await call("evidence.verify",dict(effect="payload_held",target=source["name"],methods=["sensor","geometry"],before_artifact_id=first,artifact_id=inspect_frame,instance_id=source["instance_id"]))
                assert held["status"]=="PASS",held
            if cmd["after"]==95:break
        frame=await snap(95)
        p=dict(artifact_id=frame,effect="supported_by",target=source["name"],instance_id=source["instance_id"],destination_id=located["plate"]["instance_id"],methods=["geometry","sensor"])
        log.append(dict(baseline=await call("evidence.verify",p)))
        import subprocess
        data=dict(ops=sorted(agent.history(key),key=lambda x:x["created_at"]),source=source,stamp=json.loads((photos/frame/"metadata.json").read_bytes()))
        with store.connection() as db:
            for op in data["ops"]:
                raw=db.execute("SELECT body FROM native_inputs WHERE id=?",(op["id"],)).fetchone()
                if raw:op["params"]=json.loads(raw[0])
        comp=subprocess.run([sys.argv[3],str(Path(__file__).with_name("derive_prior.py"))],input=json.dumps(data),text=True,capture_output=True)
        if comp.returncode:raise RuntimeError(comp.stderr)
        prior=json.loads(comp.stdout)
        (photos/"diagnostic-prior.json").write_text(json.dumps({frame:{source["instance_id"]:prior["center"]}}))
        log.append(dict(prior=prior,with_history=await call("evidence.verify",p)))
        log.append(dict(geometry=[o for o in agent.history(key) if o["capability"]=="geometry.spatial_relation"]))
        (case/"relation-result.json").write_text(json.dumps(log,indent=2))
        print("relation",log[-3]["baseline"]["status"],log[-2]["with_history"]["status"],flush=True)
    finally:
        await kernel.stop()

if __name__=="__main__":
    asyncio.run(run(Path(sys.argv[1]),Path(sys.argv[2])))
