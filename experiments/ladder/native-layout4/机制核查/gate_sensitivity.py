"""Offline tracker sensitivity. Load independently instrumented copies, leaving deployed sources intact."""
import importlib.util
import json
import sys
from pathlib import Path
adapters,history,current,archive,output=map(Path,sys.argv[1:])
sys.path.insert(0,str(adapters))
from rgbd_evidence import load_frame
text=(adapters/"instance_tracking.py").read_text()
gate="(dist>max(.025,.6*old_extent[0]) and votes<3)"
assert text.count(gate)==1
variants={}
for mode,condition in {"original":gate,"250mm":"(dist>.250 and votes<3)","no_distance_gate":"False"}.items():
    file=output/("offline_"+mode+".py")
    file.write_text(text.replace(gate,condition))
    spec=importlib.util.spec_from_file_location("tracker_"+mode,file)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    variants[mode]=module.project_track
rows=[]
for h in json.loads(history.read_bytes())["queries"]:
    if "source_frame" not in h:continue
    case=current if h["episode"]=="current/layout4" else archive/h["episode"]
    store=case/"runtime/var/data/photos"
    ops=json.loads(next((case/"runs/evaluations").glob("*/trace.json")).read_bytes())["operations"]
    lookup=next(o for o in ops if o["id"]==h["query"])
    s=next(o["result"] for o in ops if o["capability"]=="perception.locate" and (o.get("result") or {}).get("observation_id")==h["source_frame"] and lookup["params"]["instance_id"] in (o["result"]["instance_id"],o["result"]["object_id"]))
    image,xyz=load_frame(store/h["current_frame"])
    stamp=json.loads((store/h["current_frame"]/"metadata.json").read_bytes())
    row={"episode":h["episode"],"query":h["query"],"rgb":h["rgb_sha256"]}
    for name,track in variants.items():
        try:
            candidate,match=track(store,s,image,xyz,stamp,load_frame)
            row[name]=dict(status="matched",pixel=candidate["pixel"],distance_m=match["distance_m"])
        except ValueError as exc:row[name]=dict(status="unresolved",reason=str(exc))
    rows.append(row)
(output/"gate-sensitivity.json").write_text(json.dumps(rows,indent=2))
