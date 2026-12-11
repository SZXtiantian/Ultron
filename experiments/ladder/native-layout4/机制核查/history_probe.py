"""Read-only replay. Only completed same-ACB receipts preceding the query can supply a transport prior."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation


def result(op):
    value = op.get("result")
    return value if isinstance(value, dict) else {}


def previous(ops, capability):
    return next((op for op in reversed(ops) if op["capability"] == capability), None)


def transport(ops, source, stamp):
    # Cut off at acquisition, even if more operations ran before the verifier was dispatched.
    past = [op for op in ops if op.get("finished_at") and op["finished_at"] <= stamp["requested_at"]]
    grip = previous(past, "robot.set_gripper")
    if not grip or not result(grip).get("target_reached") or result(grip).get("target_opening") != 1:
        return None, "no_confirmed_release"
    earlier = past[:past.index(grip)]
    close = previous(earlier, "robot.set_gripper")
    if not close or result(close).get("target_opening") != 0 or not result(close).get("command_completed"):
        return None, "no_measured_closure"
    carried = earlier[earlier.index(close)+1:]
    if any(op["kind"] == "command" and op["state"] != "succeeded" for op in carried):
        return None, "uncertain_motion"
    ids = {source["instance_id"], source.get("object_id")}
    checks = [op for op in carried if op["capability"]=="evidence.verify" and op["params"].get("effect")=="payload_held"]
    if not checks or result(checks[-1]).get("status") != "PASS":
        return None, "no_positive_held_evidence"
    hold = checks[-1]
    report = result(hold)
    attempt = report.get("grasp_attempt", {})
    if close["id"] not in report.get("source_operation_ids", []) and attempt.get("close_operation") != close["id"]:
        return None, "unlinked_closure"
    if not (hold["params"].get("instance_id") in ids or attempt.get("object_id") == source["object_id"]):
        return None, "different_or_unbound_payload"
    start = previous(earlier[:earlier.index(close)], "robot.move_tip")
    end = previous(carried, "robot.move_tip")
    if (not start or not end or not all(result(op).get("target_reached") for op in (start,end))
            or source["acquired_at"] > start["finished_at"]):
        return None, "missing_source_or_end_poses"
    a,b = result(start),result(end)
    ra,rb = (Rotation.from_quat(r["orientation_xyzw"]) for r in (a,b))
    offset = ra.inv().apply(np.array(source["center_m"])-a["position_m"])
    predicted = rb.apply(offset)+b["position_m"]
    return dict(center=predicted.tolist(), evidence=[op["id"] for op in (start,close,hold,end,grip)]), None


def inspect_case(case, out, label, load_frame, project_track):
    store = case/"runtime/var/data/photos"
    trace=json.loads(next((case/"runs/evaluations").glob("*/trace.json")).read_bytes())
    ops=sorted(trace["operations"],key=lambda o:o["created_at"])
    records=[]
    for q in ops:
        if q["capability"] != "geometry.spatial_relation":
            continue
        p=q["params"]
        row=dict(episode=label, query=q["id"], observed_relation=result(q).get("status"), reason=result(q).get("reason"))
        records.append(row)
        past=[o for o in ops if o.get("finished_at") and o["finished_at"]<=q["created_at"]]
        sources=[result(o) for o in past if o["capability"]=="perception.locate" and result(o).get("status")=="PASS"
                 and p["instance_id"] in (result(o)["instance_id"],result(o)["object_id"])]
        if not sources:
            row["ineligible"]="no_owned_source";continue
        source=sources[-1]
        frame=store/p["before"]
        if source["observation_id"]==p["before"]:
            row["ineligible"]="already_in_current_frame";continue
        img,xyz=load_frame(frame)
        stamp=json.loads((frame/"metadata.json").read_bytes())
        row.update(target=source["name"], source_frame=source["observation_id"], current_frame=p["before"],
                   step=stamp["step"],rgb_sha256=hashlib.sha256((frame/"frame.jpg").read_bytes()).hexdigest())
        def track(center,cloud):
            try:
                region,match=project_track(store,{**source,"center_m":center},img,cloud,stamp,load_frame)
                return dict(status="matched",pixel=region["pixel"],bounds=region["bounds"],match=match)
            except ValueError as error:
                return dict(status="unresolved",reason=str(error))
        original=np.array(source["center_m"])
        row["baseline"]=track(original,xyz)
        prior,reason=transport(past,source,stamp)
        if reason:
            row["ineligible"]=reason;continue
        row["prior"]=prior
        center=np.array(prior["center"])
        row["with_history"]=track(center,xyz)
        row["reversed_displacement"]=track(2*original-center,xyz)
        row["missing_depth"]=track(center,np.full_like(xyz,np.nan))
        row["wrong_identity_blocked"]=transport(past,{**source,"object_id":"not-observed","instance_id":"not-observed"},stamp)[0] is None
        row["without_hold_blocked"]=transport([o for o in past if o["capability"]!="evidence.verify"],source,stamp)[0] is None
        if row["with_history"]["status"]=="matched":
            u,v=row["with_history"]["pixel"]
            cv2.circle(img,(u,v),7,(255,0,255),2)
            filename=q["id"]+".jpg"
            cv2.imwrite(str(out/filename),img)
            row["review_image"]=filename
    return records


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ("adapters","historical","current","output"):
        parser.add_argument(arg,type=Path)
    args=parser.parse_args()
    sys.path.insert(0,str(args.adapters))
    from rgbd_evidence import load_frame
    from instance_tracking import project_track
    cv2.setNumThreads(1)
    cases=[(p,p.parent.name+"/"+p.name) for p in sorted(args.historical.glob("*/*")) if p.is_dir()]
    cases.append((args.current,"current/layout4"))
    rows=[]
    for case,label in cases:
        rows.extend(inspect_case(case,args.output,label,load_frame,project_track))
    (args.output/"history.json").write_text(json.dumps({"cases_scanned":len(cases),"queries":rows},indent=2))
