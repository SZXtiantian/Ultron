"""Shortcut candidate paths while retaining measured payload, arm and observation constraints."""
import math
import numpy as np
from scipy.spatial.transform import Rotation
from control_cost import move_steps
from observed_collision import ObservedCollision


def refine_paths(paths,candidates,target,scene,model,stamp,control,start,start_rot,next_obj,destination):
    if not paths:return []
    collision=ObservedCollision(model.urdf,model,scene,target.points_m)
    from scipy.spatial import cKDTree
    support_tree=cKDTree(destination.points_m)
    basis=Rotation.from_euler('z',target.yaw_rad).as_matrix()
    body=(target.points_m-target.center_m)@basis
    bounds=body.min(axis=0),body.max(axis=0)
    solves={}
    def configuration(p,r,opening):
        key=tuple(np.round(np.r_[p,r.as_quat(),opening],6))
        if key not in solves:
            value=model.solve_rotation(p,r.as_matrix())
            q=value.get('joints_rad')
            solves[key]=np.asarray(q) if value['status']=='FEASIBLE' and collision.arm_clear(q,opening) else None
        return solves[key]
    refined=[]
    vertical=np.array([0.,0.,1.])
    for plan in paths:
        c=candidates[plan['candidate_index']]
        def point(key):return np.asarray(plan[key]['position_m'])
        tip=point('contact');release=point('release');app=point('approach');old_lift=point('inspection')
        rot=Rotation.from_quat(plan['contact']['orientation_xyzw']);end=Rotation.from_quat(plan['release']['orientation_xyzw'])
        offset=target.center_m-tip
        lifting=old_lift[2]-tip[2]
        # Separate the full measured thickness from its source by at least two arrival tolerances.
        visible=min(lifting,max(.023,target.extent_m[2]+.010))
        release_clearance=max(.018,target.extent_m[2]*.65+.010)
        dst=release+vertical*release_clearance
        retreat_dirs=[vertical*release_clearance]
        if next_obj is not None:
            towards=next_obj.center_m[:2]-release[:2]
            retreat_dirs.append(np.r_[towards/max(.001,np.linalg.norm(towards))*release_clearance*.5,release_clearance])
        routes=[]
        axis=release[:2]-tip[:2];perp=np.r_[-axis[1],axis[0],0.]/max(.001,np.linalg.norm(axis))
        for height in dict.fromkeys([visible,lifting]):
            probe=tip+vertical*height
            upper=dst.copy();upper[2]=max(probe[2],upper[2])
            middle=(probe+upper)/2
            detour=max(.025,min(.085,np.linalg.norm(target.extent_m[:2])*.5))
            for via,transit in [(None,dst),(None,upper),(middle+perp*detour,upper),(middle-perp*detour,upper),
                    (np.r_[probe[:2],point('transit')[2]],point('transit'))]:
                for retreat_dir in retreat_dirs:
                    # Keep the calibrated contact approach unchanged when a shorter standoff is not verified.
                    coords=[('approach',app,rot),('contact',tip,rot),('inspection',probe,rot)]
                    if via is not None:coords.append(('clearance',via,rot))
                    coords.extend([('transit',transit,end),('release',release,end),('retreat',release+retreat_dir,end)])
                    pos=start;q=start_rot.as_quat();cost=plan['open_steps']+plan['close_steps'];route={}
                    for name,pt,r in coords:
                        speed=plan.get(name,plan['transit'])['speed_scale'];quat=r.as_quat()
                        steps,fit=move_steps(pos,pt,q,quat,speed,control)
                        if not fit:break
                        route[name]=dict(position_m=pt.tolist(),orientation_xyzw=quat.tolist(),speed_scale=speed,estimated_steps=steps)
                        cost+=steps;pos,q=pt,quat
                    if len(route)==len(coords):routes.append((cost,route,coords))
        best=None
        for cost,route,coords in sorted(routes,key=lambda p:p[0]):
            prev_q=None
            valid=True
            # The contact-to-inspection prefix is collinear with the accepted grasp backend's
            # guarded lift. The physical verifier still gates every loaded transfer.
            for i in range(2,len(coords)):
                name,p,r=coords[i];_,last,old=coords[i-1]
                delta=(r*old.inv()).as_rotvec()
                count=max(1,math.ceil(np.linalg.norm(p-last)/.025),math.ceil(np.linalg.norm(delta)/.16))
                for a in np.linspace(0,1,count+1):
                    pos=(1-a)*last+a*p;at=Rotation.from_rotvec(a*delta)*old
                    # During release/retreat contact with the known support at the measured placement is expected.
                    if name=='inspection':
                        ik=model.solve_rotation(pos,at.as_matrix())
                        q=np.asarray(ik['joints_rad']) if ik['status']=='FEASIBLE' else None
                    else:q=configuration(pos,at,float(name=='retreat'))
                    if q is None or (prev_q is not None and np.max(np.abs(q-prev_q))>1.25):
                        valid=False;break
                    prev_q=q
                    if name in ('retreat','inspection'):continue
                    relative=at*rot.inv()
                    center=pos+relative.apply(offset)
                    # Allow contact only with the measured destination surface on final insertion.
                    support=support_tree if name=='release' and np.linalg.norm(pos-release)<=.008 else None
                    if not collision.payload_clear(center,relative.as_matrix()@basis,bounds,.003,support):
                        valid=False;break
                if not valid:break
            if valid:
                best=plan.copy()
                best.pop('clearance',None)
                best.update(route,estimated_steps=cost,trajectory_check='sampled_urdf_depth',self_filter=collision.removed)
                if next_obj is not None:
                    p=np.array(route['retreat']['position_m']);q=route['retreat']['orientation_xyzw']
                    best['next_approach_steps']=move_steps(p,next_obj.center_m+[0,0,.075],q,q,.8,control)[0]
                break
        if best is None:
            # Preserve the original backend's conservative plan and explicitly disclose its check scope.
            best=dict(plan,trajectory_check='baseline_endpoint_ik_depth_corridor',self_filter=collision.removed)
        refined.append(best)
    return refined
