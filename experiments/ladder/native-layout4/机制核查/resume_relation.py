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
        with store.connection() as db:
            key=db.execute("SELECT id FROM parents").fetchone()[0]
        row=store.read(key)
        photos=case/"runtime/var/data/photos"
        seq=100
        async def call(cap,params):
            nonlocal seq
            seq+=1
            return await agent.call(row,agent.owner(row,call=f"continued-{seq}"),cap,params)
        ops=agent.history(key)
        frame=[o for o in ops if o["capability"]=="robot.snapshot"][-1]["result"]["artifact_id"]
        located={o["result"]["name"]:o["result"] for o in ops if o["capability"]=="perception.locate"}
        source=located["carrot"]
        log=[]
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
