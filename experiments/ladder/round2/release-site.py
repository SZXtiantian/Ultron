import json,sys
from pathlib import Path
src,case=map(Path,sys.argv[1:3])
sys.path[:0]=[str(src),str(src/'agentic/adapters')]
import numpy as np
from scipy.spatial.transform import Rotation
from scipy.spatial import cKDTree
from instance_geometry import Scene,detection
from rgbd_evidence import load_frame
from ladder_kinematics import WidowXModel
from observed_collision import ObservedCollision
try:import tomllib
except ImportError:import tomli as tomllib
ops=json.loads(next((case/'runs/evaluations').glob('*/trace.json')).read_bytes())['operations'];entry=next(o for o in ops if o['id']==sys.argv[3])
par=entry['params'];p=entry['result']['operation_plan'];store=case/'runtime/var/data/photos';frame=par['before'];folder=store/frame
obj,_=detection(store,frame,par['instance_id']); dst,di=detection(store,frame,par['destination_id']);_,xyz=load_frame(folder);scene=Scene(xyz)
rot=Rotation.from_quat(p['release']['orientation_xyzw'])*Rotation.from_quat(p['contact']['orientation_xyzw']).inv()
center=np.array(p['release']['position_m'])+rot.apply(obj.center_m-p['contact']['position_m'])
xy=center[:2];rad=max(.008,.35*min(obj.extent_m[:2]));around=lambda a:a[np.linalg.norm(a[:,:2]-xy,axis=1)<rad]
points=around(scene.points);in_dst=around(dst.points_m)
stamp=json.loads((folder/'metadata.json').read_bytes());urdf=tomllib.loads((case/'runtime/config/agentic.toml').read_text())['vision']['kinematics_urdf']
model=WidowXModel(urdf,stamp['proprioception']);mask=ObservedCollision(urdf,model,scene,obj.points_m)
high=points[points[:,2]>dst.center_m[2]+.05]
out={'operation':entry['id'],'destination':di['object_id'],'radius_mm':rad*1000,'xy_m':xy.tolist(),'destination_center_z_mm':1000*dst.center_m[2],'scene_column_z_mm':1000*scene.column_top([xy],rad,np.nan)[0],'destination_pixels_in_column':len(in_dst),'all_public_points_in_column':len(points),'destination_z_range_mm':([1000*in_dst[:,2].min(),1000*in_dst[:,2].max()] if len(in_dst) else None),'points_over_destination_by_50mm':len(high),'of_those_with_confirmed_robot_surface_match':int((cKDTree(mask.self_points).query(high)[0]<.0001).sum()) if len(mask.self_points) else 0,'release_tip_z_mm':p['release']['position_m'][2]*1000,'trajectory_check':p['trajectory_check']}
print(json.dumps(out,indent=2,default=float))
