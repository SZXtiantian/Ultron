"""Read the recorded public sensor data and inspect the original tracker's rejection gates."""
import argparse
import inspect
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def make_sheet(frames, steps, dest):
    rows = []
    for i in range(0, len(steps), 3):
        tiles = []
        for step in steps[i:i + 3]:
            image = frames[step].copy()
            cv2.rectangle(image, (0, 0), (105, 27), (20, 20, 20), -1)
            cv2.putText(image, f"step {step}", (5, 20), cv2.FONT_HERSHEY_SIMPLEX, .6, (255,255,255), 1, cv2.LINE_AA)
            tiles.append(image)
        tiles += [np.zeros_like(tiles[0])] * (3 - len(tiles))
        rows.append(np.hstack(tiles))
    cv2.imwrite(str(dest), np.vstack(rows))


def replay_track(fn, store, source, image, xyz, stamp, load):
    lines, offset = inspect.getsourcelines(fn)
    gate = offset + next(i for i, line in enumerate(lines) if "if shared<" in line)
    components = []
    final = {}
    def watch(frame, event, arg):
        if frame.f_code != fn.__code__:
            return None
        v = frame.f_locals
        if event == "line" and frame.f_lineno == gate:
            components.append(dict(pixels=int(v["size"]), overlap=float(v["shared"]), shape=v["shape"].tolist(),
                                   distance_m=float(v["dist"]), flow_votes=int(v["votes"]),
                                   bounds=[int(v[k]) for k in ("x","y","w","h")]))
        if event == "return" and "alternatives" in v:
            final.update(source_colour_pixels=int(v["n"]), source_mask_pixels=int(v["inside"].sum()),
                         reliable_flow_points=len(v["tracked"]), candidate_regions_after_gates=len(v["alternatives"]),
                         distance_gate_m=max(.025,.6*float(v["old_extent"][0])), components=components)
        return watch
    try:
        sys.settrace(watch)
        region, evidence = fn(store, source, image, xyz, stamp, load)
        final.update(region=region, evidence=evidence)
    except ValueError as error:
        final["error"] = str(error)
    finally:
        sys.settrace(None)
    return final


def main(case, adapters, out):
    sys.path.insert(0, str(adapters))
    from instance_tracking import project_track
    from rgbd_evidence import load_frame
    photos = case / "runtime/var/data/photos"
    trace = json.loads(next((case/"runs/evaluations").glob("*/trace.json")).read_bytes())
    operations = trace["operations"]
    relation = next(o["params"] for o in operations if o["capability"] == "geometry.spatial_relation")
    image, xyz = load_frame(photos/relation["before"])
    stamp = json.loads((photos/relation["before"]/"metadata.json").read_bytes())
    tracks = {}
    for kind, key in (("carrot","instance_id"), ("plate","destination_id")):
        source = json.loads(next(photos.glob("*/instance-" + relation[key] + "/instance.json")).read_bytes())
        tracks[kind] = replay_track(project_track, photos, source, image, xyz, stamp, load_frame)
    video = next((case/"runs").glob("*/rec/*/main.mp4"))
    cap = cv2.VideoCapture(str(video))
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    reference = {json.loads(p.read_bytes())["step"]:cv2.imread(str(p.parent/"frame.jpg"))
                 for p in photos.glob("*/metadata.json")}
    # Compare each public snapshot against nearby video frames; the recording includes the initial observation.
    alignment = {}
    for step, photo in sorted(reference.items()):
        errors = {i:round(float(cv2.absdiff(frames[i],photo).mean()), 3)
                  for i in range(max(0,step-3),min(len(frames),step+4))}
        alignment[step] = errors
    print("frames",len(frames),"shape",frames[0].shape,"sync",alignment)
    print("tracks",tracks)
    (out/"track-replay.json").write_text(json.dumps(dict(tracks=tracks, frame_count=len(frames), alignment=alignment),indent=2))
    make_sheet(frames,[111,123,130,134,138,142,143,145,148,149,151,165],out/"spoon-first.jpg")
    make_sheet(frames,[165,173,177,180,184,185,188,192,195,196,198,200],out/"spoon-second.jpg")
    for s in (95,130,138,142,143,145,149,151,184,195):
        cv2.imwrite(str(out/f"step-{s}.jpg"),frames[s])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("case","adapters","out"):
        parser.add_argument(key,type=Path)
    args=parser.parse_args()
    main(args.case,args.adapters,args.out)
