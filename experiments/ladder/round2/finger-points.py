import sys,json
from pathlib import Path
src,case,out=map(Path,sys.argv[1:])
sys.path[:0]=[str(src),str(src/"agentic/adapters")]
from transfer_planning import complete_plans
from rgbd_evidence import load_frame
from instance_geometry import detection,Scene
from ladder_kinematics import WidowXModel
try:import tomllib
except ImportError:import tomli as tomllib
ops=json.loads(next((case/"runs/evaluations").glob("*/trace.json")).read_bytes())["operations"]
store=case/"runtime/var/data/photos"
urdf=tomllib.loads((case/"runtime/config/agentic.toml").read_text())["vision"]["kinematics_urdf"]
items=[]
for p in [o for o in ops if o["capability"]=="grasp.plan" and o["owner"]["graph_revision"]==1]:
    v=p["result"];frame=v["observation_id"];folder=store/frame
    dims=[o["result"] for o in ops if o["capability"]=="perception.locate" and (o.get("result") or {}).get("observation_id")==frame]
    plate=next(o for o in dims if o["name"]=="plate");shape,info=detection(store,frame,v["instance_id"])
    im,xyz=load_frame(folder);stamp=json.loads((folder/"metadata.json").read_bytes());model=WidowXModel(urdf,stamp["proprioception"])
    import numpy as np
    from observed_collision import ObservedCollision
    cc=ObservedCollision(urdf,model,Scene(xyz),shape.points_m)
    from scipy.spatial import cKDTree
    rad=max(.02,np.linalg.norm(shape.extent_m[:2])*.5); ix=np.linalg.norm(xyz[:,:,:2]-shape.center_m[:2],axis=2)<rad
    top=ix & (xyz[:,:,2]>.19); a=cKDTree(cc.self_points).query(xyz[top])[0] if top.any() else []
    print(info['name'],int(top.sum()),int((a<.005).sum()),cc.removed)
    for test in [[.2789,.0299,.1547],[.2812,.0365,.1544]]:
        print(test,sorted((round(cc.meshes[k][2].query((np.array(test)-pose[:3,3])@pose[:3,:3])[0],4),k) for k,pose in cc.poses(model.current,1.).items() if k in cc.meshes)[:2])
