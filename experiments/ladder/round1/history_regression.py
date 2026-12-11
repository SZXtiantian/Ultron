import sys,json
from pathlib import Path
src,history,current,archive=map(Path,sys.argv[1:])
sys.path[:0]=[str(src),str(src/"agentic/adapters")]
from agentic.kernel.services.physical_evidence import transport_receipts
from instance_tracking import project_track
from rgbd_evidence import load_frame
import numpy as np
rows=[]
for h in json.loads(history.read_bytes())["queries"]:
    if "with_history" not in h:continue
    case=current if h["episode"]=="current/layout4" else archive/h["episode"]
    store=case/"runtime/var/data/photos"
    ops=json.loads(next((case/"runs/evaluations").glob("*/trace.json")).read_bytes())["operations"]
    q=next(o for o in ops if o["id"]==h["query"])
    photo=next(o for o in ops if o["capability"]=="robot.snapshot" and o["result"]["artifact_id"]==h["current_frame"])
    source=next(o for o in ops if o["capability"]=="perception.locate" and o.get("result",{}).get("observation_id")==h["source_frame"] and q["params"]["instance_id"] in (o["result"]["instance_id"],o["result"]["object_id"]))
    prior=transport_receipts(ops,source,photo["started_at"])
    im,xyz=load_frame(store/h["current_frame"])
    stamp=json.loads((store/h["current_frame"]/"metadata.json").read_bytes())
    try:
        region,match=project_track(store,source["result"],im,xyz,stamp,load_frame,prior)
        same=region["pixel"]==h["with_history"]["pixel"]
    except ValueError:same=False
    rows.append(dict(query=q["id"],same=same,carry=bool(prior),rgb=h["rgb_sha256"]))
    if h["episode"]=="current/layout4" and prior:
        # Counterfactual intervening slip plus real recorded off-destination source before transfer.
        from instance_geometry import plan
        import copy
        negative=copy.deepcopy(ops)
        for op in negative:
            if op["id"] in prior["source_operation_ids"] and op["capability"]=="evidence.verify":
                op["result"]["status"]="FAIL"
        assert transport_receipts(negative,source,photo["started_at"]) is None
        assert transport_receipts(ops,source,photo["started_at"],photo["started_at"]-.0001) is None
        plate=next(o["result"] for o in ops if o["capability"]=="perception.locate" and (o.get("result") or {}).get("name")=="plate")
        off=plan(store,dict(operation="geometry.spatial_relation",before=h["source_frame"],instance_id=source["result"]["instance_id"],destination_id=plate["instance_id"]),load_frame,None)
        assert off["status"]=="FAIL",off
        # Duplicate the visible candidate at a second location with equally plausible public depth.
        im2=im.copy(); xyz2=xyz.copy(); x0,y0,x1,y1=region["bounds"]; w=x1-x0
        im2[y0:y1,10:10+w]=im[y0:y1,x0:x1];xyz2[y0:y1,10:10+w]=xyz[y0:y1,x0:x1]
        try:project_track(store,source["result"],im2,xyz2,stamp,load_frame,prior)
        except ValueError as exc:assert str(exc)=="ambiguous_object_track",exc
        else:raise AssertionError("duplicate accepted")
        print("negative controls PASS: slip / foreign actuation / wrong placement / duplicate",flush=True)
print(json.dumps(rows),flush=True)
assert all(r["same"] for r in rows) and len({r["rgb"] for r in rows})==9
