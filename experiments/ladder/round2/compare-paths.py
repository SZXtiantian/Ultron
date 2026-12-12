import json,sys,math
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
old,new,case=map(Path,sys.argv[1:4]);summary={}
for label,p in [('original',old),('round2',new)]:
 for e in json.loads(p.read_bytes()):
  v=e['plan'];stamp=json.loads((case/'runtime/var/data/photos'/v['observation_id']/'metadata.json').read_bytes());prop=stamp['proprioception']
  flange=np.asarray(prop['flange_pose_base']);start=flange[:3,3]+flange[:3,:3]@np.asarray(prop['flange_tip_offset'])
  q=Rotation.from_matrix(flange[:3,:3]).as_quat()
  stages=[v[k] for k in ('approach','contact','inspection','clearance','transit','release','retreat') if k in v]
  pos=[k['position_m'] for k in stages];rots=[q,*[k['orientation_xyzw'] for k in stages]]
  summary.setdefault(e['name'],{})[label]=dict(candidate=v['candidate_id'],lift_mm=round(1000*math.dist(v['contact']['position_m'],v['inspection']['position_m']),1),max_z_mm=round(max(y[2] for y in [start,*pos])*1000,1),transit_z_mm=round(1000*v['transit']['position_m'][2],1),loaded_mm=round(sum(math.dist(x,y) for x,y in zip(pos[2:-2],pos[3:-1]))*1000,1),retreat_mm=round(1000*math.dist(pos[-1],pos[-2]),1),rotation_deg=round(sum(2*math.degrees(math.acos(min(1.,abs(np.dot(a,b))))) for a,b in zip(rots,rots[1:])),1),steps=v['estimated_steps'],scope=v.get('trajectory_check','endpoint_ik_depth_corridor'))
Path(sys.argv[4]).write_text(json.dumps(summary,indent=2));print(summary)
